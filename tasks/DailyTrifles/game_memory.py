"""阴阳师内存读取（frida + 游戏内嵌 CPython）。

游戏逻辑跑在 libclient.so 内嵌的 Python 上，注入后在进程内直接读
player1.currency（物品）与 player1.heroes（式神实例，达摩类按此计数）。
"""
import json
import lzma
import os
import subprocess
import sys
import tempfile
import time

from module.logger import logger

try:
    from oas_checkin_biggod import FRIDA_SERVER_XZ
except ImportError:  # 依赖缺失时由调用方兜底
    FRIDA_SERVER_XZ = None

FRIDA_SERVER_REMOTE = '/data/local/tmp/frida-server'
FRIDA_SERVER_LOG = '/data/local/tmp/frida-server.log'
FRIDA_ENTRY = 'from frida_tools.repl import main; main()'
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0


class GameMemoryReader:
    """读取游戏内存中的物品数量：GameMemoryReader(device).read()。"""

    def __init__(self, device, js_path=None):
        self.device = device
        self.serial = getattr(device, 'serial', None)
        self.package = getattr(device, 'package', None)
        if not self.serial or not self.package:
            raise RuntimeError('设备信息不完整，无法读取内存')
        self.js_path = js_path or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), 'mem_read.js'
        )
        self._root_mode = None

    # ==================== ADB ====================

    def _shell(self, cmd, timeout=15):
        return self.device.adb_shell(cmd, timeout=timeout)

    def _root_shell(self, cmd, timeout=15):
        """root 身份执行命令。su 模式需整体加引号：adb shell 按空格拼接参数，su -c 只取一个词。"""
        mode = self._ensure_root()
        if mode == 'adb':
            return self._shell(cmd, timeout=timeout)
        return self._shell(f"su -c '{cmd}'", timeout=timeout)

    def _ensure_root(self):
        if self._root_mode:
            return self._root_mode

        if 'uid=0(' in self._shell('id'):
            self._root_mode = 'adb'
            return self._root_mode

        try:
            if 'uid=0(' in self._shell("su -c 'id'"):
                self._root_mode = 'su'
                return self._root_mode
        except Exception as e:
            logger.info(f'su 不可用: {e}')

        logger.info('尝试通过 adb root 获取 Root 权限...')
        try:
            self.device.adb_command(['root'], timeout=10)
        except Exception as e:
            raise RuntimeError(f'adb root 执行失败: {e}')

        for _ in range(10):
            time.sleep(0.5)
            try:
                if 'uid=0(' in self._shell('id', timeout=3):
                    self._root_mode = 'adb'
                    logger.info('adb root 已生效')
                    return self._root_mode
            except (subprocess.TimeoutExpired, OSError):
                continue
        raise RuntimeError('模拟器未提供 Root 权限')

    # ==================== frida-server ====================

    def _frida_pids(self):
        out = self._shell('pidof frida-server')
        return [x for x in out.split() if x.isdigit()]

    def _frida_is_root(self, pids):
        for pid in pids:
            try:
                status = self._shell(f'cat /proc/{pid}/status')
            except Exception:
                continue
            for line in status.splitlines():
                fields = line.split()
                if len(fields) > 1 and fields[0] == 'Uid:' and fields[1] == '0':
                    return True
        return False

    def _frida_installed(self):
        try:
            out = self._shell(f'ls -l {FRIDA_SERVER_REMOTE}')
        except Exception:
            return False
        return out != '' and 'No such file' not in out and FRIDA_SERVER_REMOTE in out

    def _local_frida_server(self):
        if not FRIDA_SERVER_XZ or not os.path.exists(FRIDA_SERVER_XZ):
            raise RuntimeError(f'找不到 frida-server 压缩包: {FRIDA_SERVER_XZ}')
        local = os.path.join(tempfile.gettempdir(), 'oas_frida_server_x86_64')
        if not os.path.exists(local):
            logger.info('解压 frida-server...')
            with lzma.open(FRIDA_SERVER_XZ, 'rb') as f_in, open(local, 'wb') as f_out:
                f_out.write(f_in.read())
        return local

    def _push_frida_server(self):
        local = self._local_frida_server()
        logger.info('推送 frida-server 到模拟器...')
        try:
            self._root_shell(f'rm -f {FRIDA_SERVER_REMOTE}')
        except Exception:
            pass
        self.device.adb_command(['push', local, FRIDA_SERVER_REMOTE], timeout=120)
        self._shell(f'chmod 755 {FRIDA_SERVER_REMOTE}')

    def _start_frida_server(self):
        logger.info('启动 frida-server...')
        cmd = f'rm -f {FRIDA_SERVER_LOG}; nohup {FRIDA_SERVER_REMOTE} >{FRIDA_SERVER_LOG} 2>&1 </dev/null &'
        try:
            self._root_shell(cmd, timeout=5)
        except subprocess.TimeoutExpired:
            pass  # 后台启动可能超时，进程可能已正常运行

        for _ in range(5):
            time.sleep(2)
            pids = self._frida_pids()
            if pids and self._frida_is_root(pids):
                logger.info('frida-server 已启动')
                return
        log = ''
        try:
            log = self._shell(f'cat {FRIDA_SERVER_LOG}')
        except Exception:
            pass
        raise RuntimeError(f'frida-server 启动失败: {log[:300]}')

    def _ensure_frida_server(self):
        pids = self._frida_pids()
        if pids and self._frida_is_root(pids):
            return
        if pids:
            logger.warning('frida-server 未以 root 运行，重启...')
            try:
                self._root_shell('killall frida-server')
            except Exception:
                pass
            time.sleep(1)
        if not self._frida_installed():
            self._push_frida_server()
        self._start_frida_server()

    # ==================== 读取 ====================

    def _game_pid(self):
        out = self._shell(f'pidof {self.package}')
        pids = [x for x in out.split() if x.isdigit()]
        if not pids:
            raise RuntimeError(f'游戏进程不存在: {self.package}')
        return pids[0]

    def _frida_cmd(self, pid):
        """用当前解释器调 frida 入口，绕开 Scripts/frida.exe（其内嵌解释器路径会随 toolkit 移动失效）。"""
        return [
            sys.executable, '-c', FRIDA_ENTRY,
            '-D', self.serial, '-p', str(pid), '-l', self.js_path, '-q',
        ]

    def _frida_env(self):
        env = os.environ.copy()
        env['PYTHONIOENCODING'] = 'utf-8'
        adb_binary = getattr(self.device, 'adb_binary', None)
        if adb_binary:
            adb_dir = os.path.dirname(adb_binary)
            env['PATH'] = adb_dir + os.pathsep + env.get('PATH', '')
        return env

    def read(self, timeout=90):
        """返回 {名称: 数量}，失败抛异常。"""
        self._ensure_root()
        self._ensure_frida_server()
        pid = self._game_pid()

        cmd = self._frida_cmd(pid)
        logger.info(f'注入游戏进程读取数据 (pid={pid})...')
        try:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                env=self._frida_env(),
                creationflags=_NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError('frida 读取超时')

        stdout = proc.stdout.decode('utf-8', errors='ignore')
        stderr = proc.stderr.decode('utf-8', errors='ignore')
        for line in stdout.splitlines():
            if line.startswith('RESULT='):
                payload = json.loads(line[len('RESULT='):])
                return payload['items']
            if line.startswith('ERROR='):
                raise RuntimeError(line[len('ERROR='):])
        detail = (stdout or stderr).strip()
        raise RuntimeError(f'frida 无结果输出: {detail[:300]}')
