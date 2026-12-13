# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import asyncio
import json
import threading
from fastapi import APIRouter, Body
from fastapi.responses import StreamingResponse
from pathlib import Path

from module.config.utils import write_file
from module.image.rpc import ensure_image_server_ready, get_image_client, shutdown_image_server
from module.logger import logger
from module.server.api_logger import ApiLoggingRoute
from module.ocr.rpc import ensure_ocr_server_ready, get_ocr_client, shutdown_ocr_server
from module.server.main_manager import MainManager
from module.server.updater import Updater
from module.server.i18n import I18n

home_app = APIRouter(
    prefix="/home",
    tags=["home"],
    route_class=ApiLoggingRoute,
)
update_info_lock = threading.Lock()


@home_app.get('/test')
async def home_test():
    return {'message': 'test'}


#  gcc -Wall -pedantic -shared -fPIC -o group_work.so group_work.c -lwiringPi
@home_app.get('/home_menu')
async def home_menu():
    return {'Home': [], 'Updater': [], 'Tool': []}


@home_app.get('/image_server_info')
async def image_server_info():
    ensure_image_server_ready()
    return get_image_client(refresh=True).get_server_info()


@home_app.get('/ocr_server_info')
async def ocr_server_info():
    ensure_ocr_server_ready()
    return get_ocr_client(refresh=True).get_server_info()


@home_app.post('/notify_test')
async def notify_test(setting: str, title: str, content: str):
    from module.notify.notify import Notifier
    try:
        notifier = Notifier(setting, True)
        if notifier.push(title=title, content=content):
            del notifier
            return True
        else:
            del notifier
            return False
    except Exception as e:
        logger.exception(e)
        return str(e)


@home_app.get('/kill_server')
async def kill_server():
    shutdown_image_server()
    shutdown_ocr_server()
    MainManager.signal_kill_server = True
    return 'success'


@home_app.get('/update_and_restart_stream')
async def update_and_restart_stream():
    """Stream deploy update progress and then restart server.py."""
    import subprocess
    import sys

    root_dir = Path(__file__).resolve().parents[2]
    python_exe = Path(sys.executable)
    pythonw_exe = (
        python_exe.with_name('pythonw.exe')
        if sys.platform.startswith('win')
        else python_exe
    )
    if not pythonw_exe.exists():
        pythonw_exe = python_exe

    python_cli = (
        python_exe.with_name('python.exe')
        if sys.platform.startswith('win')
        and python_exe.with_name('python.exe').exists()
        else python_exe
    )

    update_code = "\n".join([
        "import subprocess, sys, types",
        "if hasattr(sys.stdout, 'reconfigure'):",
        "    sys.stdout.reconfigure(encoding='utf-8', errors='replace')",
        "from deploy.patch import pre_checks",
        "pre_checks()",
        "from deploy.config import ExecutionError",
        "from deploy.installer import Installer",
        "from deploy.logger import logger",
        "inst = Installer()",
        "def _run_exec(self, command, allow_failure=False, output=True):",
        "    command = command.replace(r'\\\\', '/').replace('\\\\', '/')",
        "    logger.info(command)",
        "    kw = {'shell': True, 'stdin': subprocess.DEVNULL, 'stdout': subprocess.PIPE, 'stderr': subprocess.STDOUT}",
        "    if sys.platform.startswith('win'):",
        "        kw['creationflags'] = subprocess.CREATE_NO_WINDOW",
        "    p = subprocess.Popen(command, **kw)",
        "    for line in p.stdout:",
        "        if output:",
        "            try:",
        "                text = line.decode('utf-8')",
        "            except UnicodeDecodeError:",
        "                text = line.decode('gbk', errors='replace')",
        "            print(text.rstrip(), flush=True)",
        "    rc = p.wait()",
        "    if rc:",
        "        if allow_failure:",
        "            logger.info(f'[ allowed failure ], error_code: {rc}')",
        "            return False",
        "        logger.info(f'[ failure ], error_code: {rc}')",
        "        self.show_error(command)",
        "        raise ExecutionError",
        "    logger.info('[ success ]')",
        "    return True",
        "inst.execute = types.MethodType(_run_exec, inst)",
        "inst.git_install()",
        "inst.pip_install()",
        "inst.adb_install()",
    ])

    async def event_stream():
        popen_kwargs = {
            'cwd': str(root_dir),
            'stdout': asyncio.subprocess.PIPE,
            'stderr': asyncio.subprocess.STDOUT,
        }
        if sys.platform.startswith('win'):
            popen_kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW

        yield '开始拉取最新代码并更新依赖...\n'
        proc = await asyncio.create_subprocess_exec(
            str(python_cli),
            '-B',
            '-u',
            '-c',
            update_code,
            **popen_kwargs,
        )
        assert proc.stdout is not None
        while True:
            raw_line = await proc.stdout.readline()
            if not raw_line:
                break
            line = raw_line.decode('utf-8', errors='replace').rstrip('\r\n')
            if line:
                yield f'{line}\n'
        code = await proc.wait()
        if code != 0:
            yield f'__OAS_ERROR__ 更新失败，退出码: {code}\n'
            return

        yield '代码与依赖更新完成，正在准备重启 OAS 服务...\n'
        delay_launcher = (
            "import os, subprocess, sys, time; "
            "time.sleep(5); "
            "kw = {'cwd': os.getcwd(), 'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}; "
            "sys.platform.startswith('win') and kw.update({'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}); "
            "not sys.platform.startswith('win') and kw.update({'start_new_session': True}); "
            "subprocess.Popen(sys.argv[1:], **kw)"
        )
        launch_kw = {
            'cwd': str(root_dir),
            'stdin': subprocess.DEVNULL,
            'stdout': subprocess.DEVNULL,
            'stderr': subprocess.DEVNULL,
        }
        if sys.platform.startswith('win'):
            launch_kw['creationflags'] = (
                subprocess.CREATE_NO_WINDOW
                | subprocess.CREATE_NEW_PROCESS_GROUP
            )
        else:
            launch_kw['start_new_session'] = True
        subprocess.Popen(
            [str(pythonw_exe), '-B', '-c', delay_launcher, str(pythonw_exe), 'server.py', *sys.argv[1:]],
            **launch_kw,
        )

        yield '__OAS_RESTARTING__\n'
        shutdown_image_server()
        shutdown_ocr_server()
        MainManager.signal_kill_server = True

    return StreamingResponse(
        event_stream(),
        media_type='text/plain; charset=utf-8',
    )


@home_app.get('/update_and_restart')
async def update_and_restart():
    """Update OAS code via deploy.installer and restart server.py."""
    import subprocess
    import sys

    root_dir = Path(__file__).resolve().parents[2]
    python_exe = Path(sys.executable)
    pythonw_exe = (
        python_exe.with_name('pythonw.exe')
        if sys.platform.startswith('win')
        else python_exe
    )
    if not pythonw_exe.exists():
        pythonw_exe = python_exe

    python_cli = (
        python_exe.with_name('python.exe')
        if sys.platform.startswith('win')
        and python_exe.with_name('python.exe').exists()
        else python_exe
    )

    update_code = "\n".join([
        "import subprocess, sys, types",
        "if hasattr(sys.stdout, 'reconfigure'):",
        "    sys.stdout.reconfigure(encoding='utf-8', errors='replace')",
        "from deploy.patch import pre_checks",
        "pre_checks()",
        "from deploy.config import ExecutionError",
        "from deploy.installer import Installer",
        "from deploy.logger import logger",
        "inst = Installer()",
        "def _run_exec(self, command, allow_failure=False, output=True):",
        "    command = command.replace(r'\\\\', '/').replace('\\\\', '/')",
        "    logger.info(command)",
        "    kw = {'shell': True, 'stdin': subprocess.DEVNULL, 'stdout': subprocess.PIPE, 'stderr': subprocess.STDOUT}",
        "    if sys.platform.startswith('win'):",
        "        kw['creationflags'] = subprocess.CREATE_NO_WINDOW",
        "    p = subprocess.Popen(command, **kw)",
        "    for line in p.stdout:",
        "        if output:",
        "            try:",
        "                text = line.decode('utf-8')",
        "            except UnicodeDecodeError:",
        "                text = line.decode('gbk', errors='replace')",
        "            print(text.rstrip(), flush=True)",
        "    rc = p.wait()",
        "    if rc:",
        "        if allow_failure:",
        "            logger.info(f'[ allowed failure ], error_code: {rc}')",
        "            return False",
        "        logger.info(f'[ failure ], error_code: {rc}')",
        "        self.show_error(command)",
        "        raise ExecutionError",
        "    logger.info('[ success ]')",
        "    return True",
        "inst.execute = types.MethodType(_run_exec, inst)",
        "inst.git_install()",
        "inst.pip_install()",
        "inst.adb_install()",
    ])
    run_kwargs = {'cwd': str(root_dir)}
    if sys.platform.startswith('win'):
        run_kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
    result = await asyncio.to_thread(
        subprocess.run,
        [str(python_cli), '-c', update_code],
        **run_kwargs,
    )
    if result.returncode != 0:
        return f'error: update failed with exit code {result.returncode}'

    delay_launcher = (
        "import os, subprocess, sys, time; "
        "time.sleep(5); "
        "kw = {'cwd': os.getcwd(), 'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}; "
        "sys.platform.startswith('win') and kw.update({'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}); "
        "not sys.platform.startswith('win') and kw.update({'start_new_session': True}); "
        "subprocess.Popen(sys.argv[1:], **kw)"
    )
    launch_kw = {
        'cwd': str(root_dir),
        'stdin': subprocess.DEVNULL,
        'stdout': subprocess.DEVNULL,
        'stderr': subprocess.DEVNULL,
    }
    if sys.platform.startswith('win'):
        launch_kw['creationflags'] = (
            subprocess.CREATE_NO_WINDOW
            | subprocess.CREATE_NEW_PROCESS_GROUP
        )
    else:
        launch_kw['start_new_session'] = True
    subprocess.Popen(
        [str(pythonw_exe), '-B', '-c', delay_launcher, str(pythonw_exe), 'server.py', *sys.argv[1:]],
        **launch_kw,
    )
    shutdown_image_server()
    shutdown_ocr_server()
    MainManager.signal_kill_server = True
    return 'success'


@home_app.get('/update_info')
async def update_info():
    try:
        return await asyncio.to_thread(_get_update_info)
    except Exception as e:
        logger.error(e)
        return None


def _get_update_info():
    with update_info_lock:
        updater = Updater()
        return updater.get_update_info()


@home_app.get('/execute_update')
async def execute_update():
    # 下拉仓库 -> 关闭所有脚本进程 -> 最后重启oasx
    try:
        updater = Updater()
        updater.execute_pull()
    except Exception as e:
        logger.error(e)
    return '手动更新将会立即结束运行中的脚本服务, 最后你还需重启oasx'


@home_app.put('/chinese_translate')
async def chinese_translate(data: dict = Body(...)):
    try:
        I18n.save_zh_cn(data)
    except Exception as e:
        logger.error(e)
    return True


@home_app.get('/additional_translate')
async def additional_translate() -> dict:
    try:
        data = I18n.load_additions()
        return data
    except Exception as e:
        logger.error(e)
    return {}


@home_app.get('/export_diagnostic')
async def export_diagnostic(config_name: str = ''):
    from module.server.diagnostic import build_diagnostic_zip
    try:
        zip_path = build_diagnostic_zip(config_name)
        return {'success': True, 'path': str(zip_path)}
    except Exception as e:
        logger.exception(e)
        return {'success': False, 'path': '', 'error': str(e)}
