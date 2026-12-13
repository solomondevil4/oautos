# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey

import base64
import hashlib
import re

import cv2
import onepush.core
import yaml
from email.message import EmailMessage, Message
from email.utils import make_msgid
from onepush import get_notifier
from onepush.core import Provider
from onepush.exceptions import OnePushException
from onepush.providers.custom import Custom
from onepush.providers.smtp import SMTP
from onepush.providers.wechatworkbot import WechatWorkBot
from requests import Response
from smtplib import SMTPResponseException

from module.logger import logger
onepush.core.log = logger

# 企业微信机器人图片消息的限制: base64 编码前最大 2MB
WECHAT_WORK_BOT_IMAGE_MAX_SIZE = 2 * 1024 * 1024


def encode_image_jpeg(image, quality: int = 80) -> bytes | None:
    """截图(ndarray, RGB)编码为 JPEG 字节, 失败返回 None"""
    try:
        if image is None:
            return None
        img = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
        ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
        if not ok:
            return None
        return buf.tobytes()
    except Exception:
        logger.warning("Encode screenshot for push failed")
        return None


def _html_escape(text: str) -> str:
    """转义 HTML 特殊字符, 保留原始换行"""
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _build_mail_html(content: str, cids: list, filenames: list = None) -> str:
    """正文 HTML, 截图以 cid 内嵌在文字下方(支持多张)"""
    body = _html_escape(content or "")
    names = list(filenames or [])

    def _name(index: int) -> str:
        if index < len(names) and names[index]:
            return str(names[index])
        return f"reward_{index + 1}.png"

    pictures = "".join(
        '<div style="margin-top:12px;">'
        f'<img src="cid:{cid}" alt="{_html_escape(_name(index))}" '
        'style="max-width:100%;height:auto;">'
        "</div>"
        for index, cid in enumerate(cids)
    )
    return (
        '<html><body style="margin:0;">'
        '<div style="white-space:pre-wrap;overflow-wrap:break-word;">'
        f"{body}</div>"
        f"{pictures}"
        "</body></html>"
    )


def _smtp_message_parser(
    self: "SMTP",
    subject: str = '',
    title: str = '',
    content: str = '',
    From: str = None,
    user: str = None,
    To: str = None,
    image: bytes = None,
    images: list = None,
    filenames: list = None,
    **kwargs,
) -> Message:
    """SMTP 消息构造器, image 单图 / images 多图时内嵌到正文"""
    # 单图参数是多图列表的便捷形式, 同传时并入头部
    if image is not None and not images:
        images = [image]
    text = content or ""

    def _new_message():
        msg = EmailMessage()
        # Use subject if avaliable, title for compatibility with other providers
        msg["Subject"] = subject or title
        # Fallback to username if `From` address not provided
        msg["From"] = From or user
        # Send to yourself if `To` address not provided
        msg["To"] = To or user
        return msg

    if not images:
        msg = _new_message()
        msg.set_content(text)
        return msg

    cids = [make_msgid(domain="oas.local")[1:-1] for _ in images]
    try:
        msg = _new_message()
        msg.set_content(text)
        msg.add_alternative(_build_mail_html(text, cids, filenames), subtype="html")
        # 挂在 html 段上, 客户端才会按 cid 在正文里渲染
        html_part = msg.get_payload()[-1]
        for cid, item in zip(cids, images):
            subtype = "jpeg" if item[:3] == b"\xff\xd8\xff" else "png"
            html_part.add_related(
                bytes(item), maintype="image", subtype=subtype, cid=cid, disposition="inline"
            )
        return msg
    except Exception:
        logger.warning("Embed screenshots into mail body failed")
        msg = _new_message()
        msg.set_content(text)
        return msg


class Notifier:
    def __init__(self, _config: str, enable: bool=False) -> None:
        self.config_name: str = ""
        self.enable: bool = enable
        self.image_enable: bool = True

        if not self.enable:
            return
        config = {}
        try:
            for item in yaml.safe_load_all(_config):
                config.update(item)
        except Exception as e:
            logger.error("Fail to load onepush config, skip sending")
            return
        self.config = config
        # 推送截图开关, 缺省开启
        self.image_enable: bool = bool(config.pop("notify_image_enable", True))
        try:
            # 获取provider
            self.provider_name: str = self.config.pop("provider", None)
            if self.provider_name is None:
                logger.info("No provider specified, skip sending")
                return
            # 获取notifier
            self.notifier: Provider = get_notifier(self.provider_name)
            # 获取notifier的必填参数
            self.required: list[str] = self.notifier.params["required"]
        except OnePushException:
            logger.exception("Init notifier failed")
            return
        except Exception as e:
            logger.exception(e)
            return

    @property
    def supports_images(self) -> bool:
        """只有 smtp 渠道（例如 QQ 邮箱）支持把图片内嵌进正文。"""
        if not self.enable or not getattr(self, "image_enable", True):
            return False
        notifier = getattr(self, "notifier", None)
        provider = getattr(self, "provider_name", None)
        return notifier is not None and bool(provider) and provider.lower() == "smtp"

    def push(self, images: list = None, filenames: list = None, **kwargs) -> bool:
        if not self.enable:
            return False
        if not hasattr(self, "config") or not hasattr(self, "notifier"):
            # 配置解析失败, 无法推送
            logger.warning("Notifier is not initialized, skip sending")
            return False
        # 报错推送可能带一张截图(image=), 任务汇总推送带多张(images=)
        image = kwargs.pop("image", None)
        if not getattr(self, "image_enable", True):
            image = None
            images = None
        # 上一次推送残留的图片参数不能带到这一次
        self.config.pop("image", None)
        self.config.pop("images", None)
        self.config.pop("filenames", None)
        if isinstance(image, bytes):
            image_bytes = image
        else:
            image_bytes = encode_image_jpeg(image)
        if image_bytes is not None:
            if self.provider_name is None or self.notifier is None:
                image_bytes = None
            elif isinstance(self.notifier, SMTP):
                # 图片内嵌到邮件正文
                kwargs["image"] = image_bytes
                SMTP.set_message_parser(_smtp_message_parser)
        if images and self.supports_images:
            # 多图同样走 _smtp_message_parser: 参数透传给 parser 构造多图邮件
            kwargs["images"] = [bytes(item) for item in images]
            kwargs["filenames"] = list(filenames or [])
            SMTP.set_message_parser(_smtp_message_parser)
        # 更新配置
        kwargs["title"] = f"{self.config_name} {kwargs['title']}"
        self.config.update(kwargs)
        # pre check
        for key in self.required:
            if key not in self.config:
                logger.warning(
                    f"Notifier {self.notifier} require param '{key}' but not provided"
                )


        if isinstance(self.notifier, WechatWorkBot) and image_bytes is not None:
            # 企业微信机器人: 图片单独发一条 image 消息
            if len(image_bytes) <= WECHAT_WORK_BOT_IMAGE_MAX_SIZE:
                base64_str = base64.b64encode(image_bytes).decode()
                md5 = hashlib.md5(image_bytes).hexdigest()
                try:
                    url = self.notifier._prepare_url(**self.config)
                    image_resp = self.notifier.request(
                        'post',
                        url,
                        json={
                            'msgtype': 'image',
                            'image': {'base64': base64_str, 'md5': md5},
                        },
                    )
                    if isinstance(image_resp, Response) and image_resp.status_code != 200:
                        logger.warning(f'Push error image failed, HTTP {image_resp.status_code}')
                except Exception:
                    logger.warning('Push error image failed')
            else:
                logger.warning(
                    f'Error image {len(image_bytes)} bytes exceeds '
                    f'{WECHAT_WORK_BOT_IMAGE_MAX_SIZE} bytes, skip sending image'
                )

        if isinstance(self.notifier, Custom):
            if "method" not in self.config or self.config["method"] == "post":
                self.config["datatype"] = "json"
            if not ("data" in self.config or isinstance(self.config["data"], dict)):
                self.config["data"] = {}
            if "title" in kwargs:
                self.config["data"]["title"] = kwargs["title"]
            if "content" in kwargs:
                self.config["data"]["content"] = kwargs["content"]

        if self.provider_name.lower() == "gocqhttp":
            access_token = self.config.get("access_token")
            if access_token:
                self.config["token"] = access_token


        try:
            resp = self.notifier.notify(**self.config)
            if isinstance(resp, Response):
                if resp.status_code != 200:
                    logger.warning("Push notify failed!")
                    logger.warning(f"HTTP Code:{resp.status_code}")
                    return False
                else:
                    if self.provider_name.lower() == "gocqhttp":
                        return_data: dict = resp.json()
                        if return_data["status"] == "failed":
                            logger.warning("Push notify failed!")
                            logger.warning(
                                f"Return message:{return_data['wording']}")
                            return False
        except SMTPResponseException:
            logger.warning("Appear SMTPResponseException")
            pass
        except OnePushException:
            logger.exception("Push notify failed")
            return False
        except Exception as e:
            logger.exception(e)
            return False

        logger.info("Push notify success")
        return True

    def push_file(self, filename: str, content: bytes) -> bool:
        """
        企业微信机器人推送文件: 内存字节先上传临时素材(3天有效)拿到 media_id,
        再发送 file 消息, 不落盘; 其他渠道不支持, 返回 False
        :param filename: 文件名(企微消息里显示的名字)
        :param content: 文件字节内容
        """
        if not self.enable:
            return False
        if self.provider_name is None or self.notifier is None:
            return False
        if not isinstance(self.notifier, WechatWorkBot):
            logger.warning(f'Push file not supported for {self.provider_name}')
            return False
        try:
            send_url = self.notifier._prepare_url(**self.config)
            match = re.search(r'key=([0-9a-zA-Z_-]+)', send_url)
            if not match:
                logger.warning('Push file failed: webhook key not found')
                return False
            upload_url = (
                'https://qyapi.weixin.qq.com/cgi-bin/webhook/upload_media'
                f'?key={match.group(1)}&type=file'
            )
            upload_resp = self.notifier.request(
                'post',
                upload_url,
                files={'media': (filename, content, 'application/octet-stream')},
            )
            media_id = ''
            if isinstance(upload_resp, Response):
                media_id = (upload_resp.json() or {}).get('media_id', '')
            if not media_id:
                logger.warning('Push file failed: no media_id in upload response')
                return False
            resp = self.notifier.request(
                'post',
                send_url,
                json={'msgtype': 'file', 'file': {'media_id': media_id}},
            )
            if isinstance(resp, Response) and resp.status_code != 200:
                logger.warning(f'Push file failed, HTTP {resp.status_code}')
                return False
        except Exception:
            logger.exception('Push file failed')
            return False

        logger.info(f'Push file success: {filename}')
        return True



