// 阴阳师内存读取：注入内嵌 CPython 读玩家数据，输出 RESULT=<json> / ERROR=<json>
'use strict';

const MODULE = 'libclient.so';
let MOD = null;

function sym(name) {
    // frida 17 起导出查询走模块实例
    return MOD.getExportByName(name);
}

// [输出名, 配置表名, key, 来源]；currency 取 player1.currency，heroes 按 heroId 数实例（达摩类），
// name 表示 key 未知、运行时按配置表名称反查 id（新道具用这个，避免硬编码）
const SPEC = [
    ['金币', '金币', 900001, 'currency'],
    ['体力', '体力', 900003, 'currency'],
    ['勾玉', '勾玉', 900002, 'currency'],
    ['神秘的符咒', '神秘的符咒', 490001, 'currency'],
    ['大蛇的逆鳞', '大蛇的逆鳞', 900217, 'currency'],
    ['逢魔之魂', '逢魔之魂', 900218, 'currency'],
    ['被遗忘的绘本', '被遗忘的绘本', 1001416, 'currency'],
    ['八岐大蛇鳞片', '八岐大蛇鳞片', 900216, 'currency'],
    ['勋章', '勋章', 900016, 'currency'],
    ['功勋', '功勋', 900090, 'currency'],
    ['荣誉', '荣誉', 900012, 'currency'],
    ['魂玉', '魂玉', 0, 'name'],
    ['御行达摩', '御行达摩', 411, 'heroes'],
    ['御行达摩(碎片)', '御行达摩(碎片)', 434111, 'currency'],
    ['御灵境之钥', '御灵境之钥', 900215, 'currency'],
    ['痴念之卷', '痴念之卷', 900041, 'currency'],
    ['结界挑战券', '结界挑战券', 900024, 'currency'],
    ['破碎的符咒', '破碎的符咒', 490002, 'currency'],
    ['式神挑战券', '式神挑战券', 900120, 'currency'],
    ['百鬼夜行门票', '百鬼夜行门票', 900007, 'currency'],
    ['现世符咒', '现世符咒', 490004, 'currency'],
    ['皮肤券', '皮肤券', 0, 'name'],
    ['SP皮肤券', 'SP皮肤券', 0, 'name'],
    ['御札', '御札', 900178, 'currency'],
    ['寄售券', '寄售券', 900338, 'currency'],
    ['契忆', '契忆', 900622, 'currency'],
    ['百物式盘', '百物式盘', 777800, 'currency'],
    ['金御札', '金御札', 900188, 'currency'],
    ['樱饼', '樱饼', 900273, 'currency'],
    ['绘卷碎片·大', '绘卷碎片·大', 903551, 'currency'],
    ['绘卷碎片·中', '绘卷碎片·中', 903550, 'currency'],
    ['绘卷碎片·小', '绘卷碎片·小', 903549, 'currency'],
];

function buildPyCode() {
    const lines = [
        'import json',
        'import module_new.bag.BagMgr as BM',
        'G = BM.Globals',
        'p1 = G.player1',
        'pc = p1.currency',
        'heroes = p1.heroes',
        'import com.data.cdata.currency as cur',
        'cfg = cur.data',
        'spec = ' + JSON.stringify(SPEC),
        'name_ids = {}',
        'for _k in cfg.keys():',
        '    _v = cfg.get(_k)',
        '    _nm = _v.get("name") if hasattr(_v, "get") else None',
        '    if _nm:',
        '        name_ids.setdefault(_nm, []).append(_k)',
        'hero_cnt = {}',
        'for _uid, _h in heroes.items():',
        '    try:',
        '        _hid = int(getattr(_h, "heroId", -1))',
        '    except Exception:',
        '        continue',
        '    hero_cnt[_hid] = hero_cnt.get(_hid, 0) + 1',
        'items = {}',
        'used = {}',
        'for label, cfg_name, key, src in spec:',
        '    if src == "heroes":',
        '        val = hero_cnt.get(key, 0)',
        '        used[label] = key',
        '    elif src == "name":',
        '        _ids = name_ids.get(cfg_name) or []',
        '        _ids = sorted(_ids, key=lambda i: (pc.get(i) is None, i))',
        '        val = pc.get(_ids[0]) if _ids else None',
        '        used[label] = _ids[0] if _ids else None',
        '    else:',
        '        val = pc.get(key)',
        '        used[label] = key',
        '    items[label] = int(val) if val is not None else 0',
        // ensure_ascii=True：输出纯 ASCII，避免子进程 stdout 编码差异导致中文乱码
        'RESULT = json.dumps({"items": items, "ids": used}, ensure_ascii=True)',
    ];
    return lines.join('\n') + '\n';
}

function main() {
    MOD = Process.findModuleByName(MODULE);
    if (MOD === null) {
        console.log('ERROR=' + JSON.stringify({ error: 'libclient.so 未加载' }));
        return;
    }
    let state = null;
    try {
        const PyInterpreterState_Head = new NativeFunction(sym('PyInterpreterState_Head'), 'pointer', []);
        const PyGILState_Ensure = new NativeFunction(sym('PyGILState_Ensure'), 'int', []);
        const PyGILState_Release = new NativeFunction(sym('PyGILState_Release'), 'void', ['int']);
        const PyImport_AddModule = new NativeFunction(sym('PyImport_AddModule'), 'pointer', ['pointer']);
        const PyModule_GetDict = new NativeFunction(sym('PyModule_GetDict'), 'pointer', ['pointer']);
        const PyRun_String = new NativeFunction(sym('PyRun_String'), 'int', ['pointer', 'int', 'pointer', 'pointer']);
        const PyDict_GetItemString = new NativeFunction(sym('PyDict_GetItemString'), 'pointer', ['pointer', 'pointer']);
        const PyObject_Repr = new NativeFunction(sym('PyObject_Repr'), 'pointer', ['pointer']);
        const PyUnicode_AsUTF8 = new NativeFunction(sym('PyUnicode_AsUTF8'), 'pointer', ['pointer']);

        if (PyInterpreterState_Head().isNull()) {
            throw new Error('游戏 Python 解释器未初始化');
        }
        state = PyGILState_Ensure();
        const dict = PyModule_GetDict(PyImport_AddModule(Memory.allocUtf8String('__main__')));
        // 该内嵌 CPython 的 PyRun_String 返回值不可靠，以 RESULT 是否生成判断
        const rc = PyRun_String(Memory.allocUtf8String(buildPyCode()), 257, dict, dict); // Py_file_input
        const obj = PyDict_GetItemString(dict, Memory.allocUtf8String('RESULT'));
        if (obj.isNull()) {
            throw new Error('RESULT 未生成 rc=' + rc);
        }
        // RESULT 是 str 时直接取 UTF-8；非 str 才退回 repr
        let cstr = PyUnicode_AsUTF8(obj);
        if (cstr.isNull()) {
            cstr = PyUnicode_AsUTF8(PyObject_Repr(obj));
        }
        if (cstr.isNull()) {
            throw new Error('结果读取失败');
        }
        console.log('RESULT=' + cstr.readCString());
    } catch (e) {
        console.log('ERROR=' + JSON.stringify({ error: String(e) }));
    } finally {
        if (state !== null) {
            try {
                const PyGILState_Release = new NativeFunction(sym('PyGILState_Release'), 'void', ['int']);
                PyGILState_Release(state);
            } catch (e) { /* ignore */ }
        }
    }
}

main();
