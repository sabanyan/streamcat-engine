import copy
import importlib.util
import sys
import types
import unittest
from unittest.mock import patch


def _install_standalone_stubs():
    """
    streamcat.core / streamcat.store / streamcat.depo が未インストールの単体環境でも
    streamcat.engine の全パイプライン (Parser -> SaverActivator -> OutsTerminator -> Pruner -> Invoker)
    を結合検証できるよう最小限のスタブモジュールを構築する
    """
    saved_modules = {}
    module_names = [
        'streamcat.core',
        'streamcat.store',
        'streamcat.store.finder',
        'streamcat.store.auth',
        'streamcat.depo',
        'streamcat.depo.std',
        'streamcat.depo.std.commands',
        'streamcat.depo.std.commands.scmd',
        'streamcat.depo.std.commands.scmd.script',
    ]
    for name in module_names:
        saved_modules[name] = sys.modules.get(name)

    core_mod = types.ModuleType('streamcat.core')

    class PortTypes(list):
        _ALIASES = {'frame': 'mcmd'}

        def __init__(self, types):
            raw = [types] if isinstance(types, str) else list(types)
            super().__init__(self._ALIASES.get(t, t) for t in raw)

        def __contains__(self, other):
            if isinstance(other, (list, tuple, set)):
                norm = {self._ALIASES.get(t, t) for t in other}
                return '*' in self or '*' in norm or bool(set(self) & norm)
            return super().__contains__(self._ALIASES.get(other, other))

    class Port:
        def __init__(self, label:str, types='mcmd'):
            self.label = label
            self.types = PortTypes(types)

        def __eq__(self, other):
            return isinstance(other, Port) and self.label == other.label

        def __ne__(self, other):
            return not self.__eq__(other)

        def __lt__(self, other):
            return self.label < other.label

        def __gt__(self, other):
            return self.label > other.label

        def __hash__(self):
            return hash(self.label)

        def __repr__(self):
            return f'Port({self.label})'

    class Command:
        def __init__(self, label:str=''):
            self.label = label
            self.i_ports = []
            self.o_ports = []
            self.context = {}

        def run(self, args=None, inputs=None):
            return {}

        def dtor(self, args=None):
            pass

    class Store:
        def __init__(self, uuid:str='store-root', label:str='ライブラリ'):
            self.uuid = uuid
            self.label = label

        def find_parent(self):
            return self

    class SavableDatum:
        FRAME_TYPE = 'frame'
        FLOW_TYPE = 'flow'
        ACTIVITY_TYPE = 'activity'
        ACTIVITY_FOLDER_UUID = 'activity-folder'

        @staticmethod
        def _increment_file_name(name:str) -> str:
            import re
            m = re.match(r'^(.*)\((\d+)\)$', name)
            if m:
                return f'{m.group(1)}({int(m.group(2)) + 1})'
            return f'{name}(1)'

    class Tmp:
        @staticmethod
        def remove_files():
            pass

    core_mod.Port = Port
    core_mod.Command = Command
    core_mod.Store = Store
    core_mod.SavableDatum = SavableDatum
    core_mod.Tmp = Tmp

    store_mod = types.ModuleType('streamcat.store')

    class CommandException(Exception):
        pass

    class Matrix:
        def __init__(self, rows):
            self.rows = rows

    class ModuleStore(list):
        pass

    class ApparentOut:
        def __init__(self, out_point, datum):
            self.out_point = out_point
            self.datum = datum

    class ApparentOuts:
        def __init__(self):
            self.outs = []
            self.caches = []
            self.exs = []

    class FlowData:
        def __init__(self, flow_json:dict):
            self._json = copy.deepcopy(flow_json)

        def valid_flow_json_or_raise(self):
            if not isinstance(self._json, dict):
                raise ValueError('invalid flow json')

        def copy(self):
            return FlowData(self._json)

        @property
        def params(self):
            return self._json.get('params') or []

        @property
        def has_nodes(self):
            return bool(self._json.get('nodes'))

        def get_nodes(self, use_exec_auth:bool=False):
            return self._json.get('nodes') or []

        @property
        def i_ports(self):
            ports = self._json.get('ports') or [[], []]
            return ports[0] if len(ports) > 0 else []

        @property
        def o_ports(self):
            ports = self._json.get('ports') or [[], []]
            return ports[1] if len(ports) > 1 else []

    class Flow:
        def __init__(self, session, uuid, label, flow_data:FlowData, parent_store=None):
            self._session = session
            self.uuid = uuid
            self.label = label or ''
            self.flow_data = flow_data
            self._parent_store = parent_store or Store()

        def find_parent(self):
            return self._parent_store

    store_mod.CommandException = CommandException
    store_mod.Matrix = Matrix
    store_mod.ModuleStore = ModuleStore
    store_mod.ApparentOut = ApparentOut
    store_mod.ApparentOuts = ApparentOuts
    store_mod.FlowData = FlowData
    store_mod.Flow = Flow

    finder_mod = types.ModuleType('streamcat.store.finder')

    class FakeActivity:
        def __init__(self, label, flow, args):
            self.uuid = 'act-uuid-1'
            self.label = label
            self.flow = flow
            self.args = args
            self._start_at = '2026-12-30 00:00:00'
            self.saved = False
            self.completed = False

        def save(self):
            self.saved = True

        def reload(self):
            return self

    class FakeActivityFolder:
        def __init__(self):
            self.activities = []

        def create_activity(self, label, flow, args):
            act = FakeActivity(label, flow, args)
            self.activities.append(act)
            return act

    class DatumFinder:
        registry = {}
        activity_folder = FakeActivityFolder()
        cache_store = Store('cache-folder', 'キャッシュ')

        def __init__(self, session=None):
            self._session = session

        def find_by_uuid(self, uuid):
            if uuid not in self.registry:
                raise KeyError(f'UUID not found: {uuid}')
            return self.registry[uuid]

        def load_activity_folder(self):
            return self.activity_folder

        def load_cache_folder(self):
            return self.cache_store

    finder_mod.DatumFinder = DatumFinder

    auth_mod = types.ModuleType('streamcat.store.auth')

    class NotAuthorizedException(Exception):
        pass

    auth_mod.NotAuthorizedException = NotAuthorizedException

    depo_mod = types.ModuleType('streamcat.depo')
    std_mod = types.ModuleType('streamcat.depo.std')
    cmds_mod = types.ModuleType('streamcat.depo.std.commands')
    scmd_mod = types.ModuleType('streamcat.depo.std.commands.scmd')
    script_mod = types.ModuleType('streamcat.depo.std.commands.scmd.script')

    class SCommand(Command):
        pass

    class SaverCommand(SCommand):
        executed_records = []

        def __init__(self, label='saver'):
            super().__init__(label)
            self.i_ports = [Port('i', ['mcmd', 'matrix', 'frame']), Port('folder', ['store'])]
            self.o_ports = [Port('o', ['mcmd', 'frame'])]

        def run(self, args=None, inputs=None):
            src_point = (args or {}).get('src_point')
            rec = {'src_point_id': src_point.id if src_point else None, 'data': inputs['i']}
            self.executed_records.append(rec)
            return {'o': {'saved': inputs['i'], 'src_point': src_point}}

    class CacheSaverCommand(SCommand):
        executed_points = []

        def __init__(self):
            super().__init__('cachesaver')
            self.i_ports = [Port('i', ['mcmd', 'matrix', 'frame'])]
            self.o_ports = [Port('o', ['mcmd', 'frame']), Port('u', ['mcmd', 'frame'])]

        def run(self, args=None, inputs=None):
            pt = (args or {}).get('point')
            self.executed_points.append(pt.id if pt else None)
            return {'o': inputs['i'], 'u': {'cache_of': pt.id if pt else None}}

    class AssertCommand(Command):
        pass

    class RunfuncCommand(Command):
        pass

    class MnewnumberCommand(Command):
        def __init__(self):
            super().__init__('mnewnumber')
            self.i_ports = []
            self.o_ports = [Port('o', ['mcmd', 'frame'])]

        def run(self, args=None, inputs=None):
            l = int((args or {}).get('l', 3))
            start = int((args or {}).get('S', 1))
            step = int((args or {}).get('I', 1))
            rows = [[str(start + i * step)] for i in range(l)]
            return {'o': rows}

    class McutCommand(Command):
        def __init__(self):
            super().__init__('mcut')
            self.i_ports = [Port('i', ['mcmd', 'matrix', 'frame'])]
            self.o_ports = [Port('o', ['mcmd', 'frame'])]

        def run(self, args=None, inputs=None):
            data = inputs['i']
            rows = data.rows if isinstance(data, Matrix) else data
            return {'o': list(rows)}

    class MjoinCommand(Command):
        def __init__(self):
            super().__init__('mjoin')
            self.i_ports = [
                Port('i', ['mcmd', 'matrix', 'frame']),
                Port('m', ['mcmd', 'matrix', 'frame']),
            ]
            self.o_ports = [Port('o', ['mcmd', 'frame'])]

        def run(self, args=None, inputs=None):
            return {'o': {'joined': (inputs['i'], inputs['m'])}}

    class PassthroughVisCommand(Command):
        def __init__(self, label, i_types=('mcmd', 'matrix', 'frame'), o_types=('mcmd', 'frame')):
            super().__init__(label)
            self.i_ports = [Port('i', list(i_types))]
            self.o_ports = [Port('o', list(o_types))]

        def run(self, args=None, inputs=None):
            data = inputs['i']
            rows = data.rows if isinstance(data, Matrix) else data
            return {'o': rows}

    class VisualizerCommand(Command):
        def __init__(self, label='csvtohtmltable'):
            super().__init__(label)
            self.i_ports = [Port('i', ['out'])]
            self.o_ports = [Port('o', ['out'])]

        def run(self, args=None, inputs=None):
            res = types.SimpleNamespace(result={'reader': inputs['i']})
            return {'o': res}

    class RunsCommand(Command):
        def __init__(self):
            super().__init__('runs')
            self.i_ports = [Port('*', ['mcmd', 'frame'])]
            self.o_ports = [Port('*', ['out'])]

        def run(self, args=None, inputs=None):
            return {k: v for k, v in (inputs or {}).items()}

    class ActivityCommand(Command):
        def __init__(self):
            super().__init__('activity')
            self.i_ports = [Port('*', ['out'])]
            self.o_ports = [Port('o', ['outs'])]

        def run(self, args=None, inputs=None):
            outs_obj = args['outs']
            points_map = args.get('points') or {}
            args['activity'].completed = True
            for port_label, val in (inputs or {}).items():
                out_pt = points_map.get(port_label)
                datum = val['saved'] if isinstance(val, dict) and 'saved' in val else val
                outs_obj.outs.append(ApparentOut(out_pt, datum))
            return {'o': outs_obj}

    class CommandLink:
        def __init__(self, command_id:str):
            self.command_id = command_id

        def resolve(self):
            cid = self.command_id
            if cid == 'saver':
                return SaverCommand()
            if cid == 'cachesaver':
                return CacheSaverCommand()
            if cid == 'mnewnumber':
                return MnewnumberCommand()
            if cid == 'mcut':
                return McutCommand()
            if cid == 'mjoin':
                return MjoinCommand()
            if cid in ('convtoutf8', 'rowrange', 'align', 'to_list'):
                return PassthroughVisCommand(cid)
            if cid == 'csvtohtmltable':
                return VisualizerCommand(cid)
            if cid == 'runs':
                return RunsCommand()
            if cid == 'activity':
                return ActivityCommand()
            raise KeyError(f'Unknown commandId in test stub: {cid}')

    script_mod.SaverCommand = SaverCommand
    cmds_mod.SCommand = SCommand
    cmds_mod.AssertCommand = AssertCommand
    cmds_mod.RunfuncCommand = RunfuncCommand
    cmds_mod.CommandLink = CommandLink

    sys.modules['streamcat.core'] = core_mod
    sys.modules['streamcat.store'] = store_mod
    sys.modules['streamcat.store.finder'] = finder_mod
    sys.modules['streamcat.store.auth'] = auth_mod
    sys.modules['streamcat.depo'] = depo_mod
    sys.modules['streamcat.depo.std'] = std_mod
    sys.modules['streamcat.depo.std.commands'] = cmds_mod
    sys.modules['streamcat.depo.std.commands.scmd'] = scmd_mod
    sys.modules['streamcat.depo.std.commands.scmd.script'] = script_mod

    return saved_modules


_HAS_FULL_STREAMCAT = importlib.util.find_spec('streamcat.core') is not None
_SAVED_MODULES = None
if not _HAS_FULL_STREAMCAT:
    _SAVED_MODULES = _install_standalone_stubs()


def tearDownModule():
    global _SAVED_MODULES
    if _SAVED_MODULES is not None:
        for name, mod in _SAVED_MODULES.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod
        _SAVED_MODULES = None


def _make_data_dest_node(node_id:str, src_point_id, store_uuid:str='store-root'):
    srcs = {} if src_point_id is None else {'i': src_point_id}
    return {
        'id': node_id,
        'label': 'ライブラリ',
        'type': 'flow',
        'classification': 'data_dest',
        'args': {},
        'flow': {
            'label': 'ライブラリ',
            'nodes': [
                {'id': 'd', 'label': 'd', 'type': 'frame', 'dataSource': 'csv'},
                {'id': 's', 'label': 'ライブラリ', 'type': 'store', 'uuid': store_uuid},
                {
                    'id': 'c1',
                    'label': 'c1',
                    'type': 'command',
                    'commandId': 'saver',
                    'args': {},
                    'srcs': {'i': 'd', 'folder': 's'},
                    'dsts': {'o': 'd1'},
                },
                {'id': 'd1', 'label': 'd1', 'type': 'frame', 'dataSource': 'csv'},
            ],
            'ports': [[{'type': 'frame', 'label': 'i', 'nodeId': 'd'}], []],
            'params': [],
        },
        'srcs': srcs,
        'dsts': {},
    }


def _make_datasource_subflow_node(node_id:str, dst_point_id:str, rows:int=4):
    return {
        'id': node_id,
        'label': '連番データの新規生成',
        'type': 'flow',
        'classification': 'data_source',
        'args': {},
        'flow': {
            'label': '連番データの新規生成',
            'nodes': [
                {
                    'id': 'c1',
                    'label': 'mnewnumber',
                    'type': 'command',
                    'commandId': 'mnewnumber',
                    'args': {'I': '1', 'S': '1', 'l': str(rows)},
                    'srcs': {},
                    'dsts': {'o': 'd'},
                },
                {'id': 'd', 'label': 'd', 'type': 'frame', 'dataSource': 'csv'},
            ],
            'ports': [[], [{'type': 'frame', 'label': 'o', 'nodeId': 'd'}]],
            'params': [],
        },
        'srcs': {},
        'dsts': {'o': dst_point_id},
    }


@unittest.skipIf(_HAS_FULL_STREAMCAT, '単体スタブ検証用テスト (統合環境ではtest_datasource.pyで検証)')
class UnreachableDataDestUnitTest(unittest.IsolatedAsyncioTestCase):
    """
    issue#33: データソースに辿れないデータデストが存在する場合でも、
    データソースに辿れる他のデータデストの実行結果が出力されることの単体検証
    """

    def setUp(self):
        from streamcat.core import Store
        from streamcat.store.finder import DatumFinder
        from streamcat.depo.std.commands.scmd.script import SaverCommand
        from streamcat.depo.std.commands import CommandLink

        self.store = Store('store-root', 'ライブラリ')
        DatumFinder.registry.clear()
        DatumFinder.registry['store-root'] = self.store
        DatumFinder.activity_folder.activities.clear()
        SaverCommand.executed_records.clear()
        CommandLink('cachesaver').resolve().executed_points.clear()

    def _extract_outs(self, job):
        from streamcat.store import ApparentOuts
        for _, datum in job.join().items():
            if isinstance(datum, ApparentOuts):
                return {out.out_point.id: out.datum for out in datum.outs}
        return {}

    def _extract_vis(self, job):
        from streamcat.store import ApparentOuts
        for _, datum in job.join().items():
            if isinstance(datum, ApparentOuts):
                return {out.out_point.id: out.datum.result['reader'] for out in datum.outs}
        return {}

    async def test_issue33_datasource_subflow_with_empty_point_datadest(self):
        """
        Issue #33 再現構成:
        [連番データの新規生成] -> d1(OUT) -> [ライブラリ(o1)]
                                  d2(OUT) -> [ライブラリ(o2)]
        d2側のデータデストが存在してもd1側の実行結果が出力されること
        """
        from streamcat.store import Flow, FlowData
        from streamcat.depo.std.commands.scmd.script import SaverCommand
        from streamcat.engine import aexecute, FlowCommand

        flow_json = {
            'label': 'issue33',
            'nodes': [
                _make_datasource_subflow_node('src1', 'd1', rows=3),
                {'id': 'd1', 'label': 'd1', 'type': 'frame', 'dataSource': 'csv'},
                _make_data_dest_node('o1', 'd1'),
                {'id': 'd2', 'label': 'd2', 'type': 'frame', 'dataSource': 'csv'},
                _make_data_dest_node('o2', 'd2'),
            ],
            'ports': [
                [],
                [
                    {'type': 'frame', 'label': 'd1', 'nodeId': 'd1'},
                    {'type': 'frame', 'label': 'd2', 'nodeId': 'd2'},
                ],
            ],
            'params': [],
        }

        flow = Flow(None, 'flow-1', 'issue33', FlowData(flow_json), self.store)
        job = await aexecute(FlowCommand(flow), {}, {})
        outs = self._extract_outs(job)

        self.assertEqual(outs, {'d1': [['1'], ['2'], ['3']]})
        self.assertEqual(len(SaverCommand.executed_records), 1)
        self.assertEqual(SaverCommand.executed_records[0]['src_point_id'], 'd1')

    async def test_unreachable_command_chain_and_partial_two_input_join(self):
        """
        1) 空Point -> mcut -> d2 -> データデスト
        2) 到達可能Point(d1) + 空Point(d_empty) -> mjoin -> d3 -> データデスト
        が混在していても、到達可能な d1 -> データデスト の実行結果が出力されること
        """
        from streamcat.store import Flow, FlowData
        from streamcat.depo.std.commands.scmd.script import SaverCommand
        from streamcat.engine import aexecute, FlowCommand

        flow_json = {
            'label': 'chain_and_join',
            'nodes': [
                {
                    'id': 'd0',
                    'label': 'd0',
                    'type': 'frame',
                    'value': [['A', '10'], ['B', '20']],
                    'dataSource': 'csv',
                },
                {
                    'id': 'c_ok',
                    'label': 'c_ok',
                    'type': 'command',
                    'commandId': 'mcut',
                    'args': {},
                    'srcs': {'i': 'd0'},
                    'dsts': {'o': 'd1'},
                },
                {'id': 'd1', 'label': 'd1', 'type': 'frame', 'dataSource': 'csv'},
                _make_data_dest_node('o1', 'd1'),
                # 到達不能チェーン1: d_empty -> c_dead -> d2 -> o2
                {'id': 'd_empty', 'label': 'd_empty', 'type': 'frame', 'dataSource': 'csv'},
                {
                    'id': 'c_dead',
                    'label': 'c_dead',
                    'type': 'command',
                    'commandId': 'mcut',
                    'args': {},
                    'srcs': {'i': 'd_empty'},
                    'dsts': {'o': 'd2'},
                },
                {'id': 'd2', 'label': 'd2', 'type': 'frame', 'dataSource': 'csv'},
                _make_data_dest_node('o2', 'd2'),
                # 到達不能チェーン2 (片側のみ到達可能な2入力mjoin): d1 + d_empty2 -> c_join -> d3 -> o3
                {'id': 'd_empty2', 'label': 'd_empty2', 'type': 'frame', 'dataSource': 'csv'},
                {
                    'id': 'c_join',
                    'label': 'c_join',
                    'type': 'command',
                    'commandId': 'mjoin',
                    'args': {},
                    'srcs': {'i': 'd1', 'm': 'd_empty2'},
                    'dsts': {'o': 'd3'},
                },
                {'id': 'd3', 'label': 'd3', 'type': 'frame', 'dataSource': 'csv'},
                _make_data_dest_node('o3', 'd3'),
            ],
            'ports': [[], []],
            'params': [],
        }

        flow = Flow(None, 'flow-2', 'chain_and_join', FlowData(flow_json), self.store)
        job = await aexecute(FlowCommand(flow), {}, {})
        outs = self._extract_outs(job)

        self.assertEqual(outs, {'d1': [['A', '10'], ['B', '20']]})
        self.assertEqual(len(SaverCommand.executed_records), 1)

    async def test_shared_subflow_with_reachable_and_unreachable_branches(self):
        """
        2入力2データデスト(および出力Port)を持つサブフローにおいて、
        片方の入力が空PointでもPrunerにより不要経路が切断され、もう片方のデータデストが出力されること
        """
        from streamcat.store import Flow, FlowData
        from streamcat.store.finder import DatumFinder
        from streamcat.engine import aexecute, FlowCommand

        sub_flow_json = {
            'label': 'sub',
            'nodes': [
                {'id': 'in1', 'label': 'in1', 'type': 'frame', 'dataSource': 'csv'},
                {
                    'id': 'sc1',
                    'label': 'sc1',
                    'type': 'command',
                    'commandId': 'mcut',
                    'args': {},
                    'srcs': {'i': 'in1'},
                    'dsts': {'o': 'sub_d1'},
                },
                {'id': 'sub_d1', 'label': 'sub_d1', 'type': 'frame', 'dataSource': 'csv'},
                _make_data_dest_node('sub_o1', 'sub_d1'),
                {'id': 'in2', 'label': 'in2', 'type': 'frame', 'dataSource': 'csv'},
                {
                    'id': 'sc2',
                    'label': 'sc2',
                    'type': 'command',
                    'commandId': 'mcut',
                    'args': {},
                    'srcs': {'i': 'in2'},
                    'dsts': {'o': 'sub_d2'},
                },
                {'id': 'sub_d2', 'label': 'sub_d2', 'type': 'frame', 'dataSource': 'csv'},
                _make_data_dest_node('sub_o2', 'sub_d2'),
            ],
            'ports': [
                [
                    {'type': 'frame', 'label': 'in1', 'nodeId': 'in1'},
                    {'type': 'frame', 'label': 'in2', 'nodeId': 'in2'},
                ],
                [
                    {'type': 'frame', 'label': 'out2', 'nodeId': 'sub_d2'},
                ],
            ],
            'params': [],
        }
        DatumFinder.registry['sub-uuid'] = Flow(None, 'sub-uuid', 'sub', FlowData(sub_flow_json), self.store)

        main_flow_json = {
            'label': 'main',
            'nodes': [
                _make_datasource_subflow_node('gen', 'D1', rows=2),
                {'id': 'D1', 'label': 'D1', 'type': 'frame', 'dataSource': 'csv'},
                {'id': 'D_empty', 'label': 'D_empty', 'type': 'frame', 'dataSource': 'csv'},
                {
                    'id': 'f1',
                    'label': 'f1',
                    'type': 'flow',
                    'uuid': 'sub-uuid',
                    'args': {},
                    'srcs': {'in1': 'D1', 'in2': 'D_empty'},
                    'dsts': {'out2': 'D_out2'},
                },
                {'id': 'D_out2', 'label': 'D_out2', 'type': 'frame', 'dataSource': 'csv'},
            ],
            'ports': [
                [],
                [{'type': 'frame', 'label': 'D_out2', 'nodeId': 'D_out2'}],
            ],
            'params': [],
        }

        flow = Flow(None, 'main-uuid', 'main', FlowData(main_flow_json), self.store)
        job = await aexecute(FlowCommand(flow), {}, {})
        outs = self._extract_outs(job)

        self.assertEqual(outs, {'sub_d1': [['1'], ['2']]})

    async def test_unconnected_datadest_ports_do_not_raise_or_block(self):
        """
        入力未接続のデータデスト (srcs={'i': ''} や srcs={}) が存在しても
        IndexErrorにならず到達可能なデータデストが出力されること
        """
        from streamcat.store import Flow, FlowData
        from streamcat.engine import aexecute, FlowCommand

        flow_json = {
            'label': 'unconnected_dests',
            'nodes': [
                _make_datasource_subflow_node('src1', 'd1', rows=2),
                {'id': 'd1', 'label': 'd1', 'type': 'frame', 'dataSource': 'csv'},
                _make_data_dest_node('o1', 'd1'),
                _make_data_dest_node('o_blank', ''),
                _make_data_dest_node('o_missing', None),
            ],
            'ports': [[], []],
            'params': [],
        }

        flow = Flow(None, 'flow-unconn', 'unconnected_dests', FlowData(flow_json), self.store)
        job = await aexecute(FlowCommand(flow), {}, {})
        outs = self._extract_outs(job)

        self.assertEqual(outs, {'d1': [['1'], ['2']]})

    async def test_all_datadests_unreachable_still_completes_empty_activity(self):
        """
        全てのデータデストがデータソースに到達しない場合は空の結果({})で正常終了すること
        """
        from streamcat.store import Flow, FlowData
        from streamcat.store.finder import DatumFinder
        from streamcat.engine import aexecute, FlowCommand

        flow_json = {
            'label': 'only_unreachable',
            'nodes': [
                {'id': 'd2', 'label': 'd2', 'type': 'frame', 'dataSource': 'csv'},
                _make_data_dest_node('o2', 'd2'),
            ],
            'ports': [[], [{'type': 'frame', 'label': 'd2', 'nodeId': 'd2'}]],
            'params': [],
        }

        flow = Flow(None, 'flow-empty', 'only_unreachable', FlowData(flow_json), self.store)
        job = await aexecute(FlowCommand(flow), {}, {})
        outs = self._extract_outs(job)

        self.assertEqual(outs, {})
        self.assertEqual(len(DatumFinder.activity_folder.activities), 1)
        self.assertTrue(DatumFinder.activity_folder.activities[0].completed)

    async def test_preview_and_cache_ignore_unreachable_points(self):
        """
        プレビュー(vis)とキャッシュ(makeCache)においても到達不能なPointが他の到達可能なPointを阻害しないこと
        """
        from streamcat.store import Flow, FlowData
        from streamcat.depo.std.commands import CommandLink
        from streamcat.engine import aexecute, FlowCommand

        flow_json = {
            'label': 'vis_and_cache',
            'nodes': [
                _make_datasource_subflow_node('src1', 'd1', rows=2),
                {'id': 'd1', 'label': 'd1', 'type': 'frame', 'dataSource': 'csv', 'makeCache': True},
                _make_data_dest_node('o1', 'd1'),
                {'id': 'd2', 'label': 'd2', 'type': 'frame', 'dataSource': 'csv', 'makeCache': True},
                _make_data_dest_node('o2', 'd2'),
            ],
            'ports': [[], []],
            'params': [],
        }

        # 1) d1とd2の同時プレビュー: 到達可能なd1のみ返ること
        flow = Flow(None, 'flow-vis', 'vis_and_cache', FlowData(flow_json), self.store)
        vis_args = {
            'd1': {'args': {'visualizer': 'csvtohtmltable', 'offset': 0, 'limit': 10}},
            'd2': {'args': {'visualizer': 'csvtohtmltable', 'offset': 0, 'limit': 10}},
        }
        vis_job = await aexecute(FlowCommand(flow), {'vis': vis_args, 'use_cache': True}, {})
        vis_outs = self._extract_vis(vis_job)
        self.assertEqual(vis_outs, {'d1': [['1'], ['2']]})

        # キャッシュ保存も到達可能なd1に対してのみ実行されること
        cache_cls = type(CommandLink('cachesaver').resolve())
        self.assertEqual(cache_cls.executed_points, ['d1'])

        # 2) 到達不能なd2単独プレビュー: 空Dictが返ること
        only_dead_vis = {'d2': {'args': {'visualizer': 'csvtohtmltable', 'offset': 0, 'limit': 10}}}
        dead_job = await aexecute(FlowCommand(flow), {'vis': only_dead_vis, 'use_cache': False}, {})
        self.assertEqual(self._extract_vis(dead_job), {})

    async def test_deeply_nested_subflow_with_reachable_and_unreachable_datadests(self):
        """
        Main -> Sub1 -> Sub2 の多段ネストされたサブフロー内に
        到達可能なデータデストと到達不能なデータデストが混在していても、到達可能な結果が出力されること
        """
        from streamcat.store import Flow, FlowData
        from streamcat.store.finder import DatumFinder
        from streamcat.engine import aexecute, FlowCommand

        sub2_json = {
            'label': 'sub2',
            'nodes': [
                {'id': 's2_in_ok', 'label': 's2_in_ok', 'type': 'frame', 'dataSource': 'csv'},
                _make_data_dest_node('s2_dest_ok', 's2_in_ok'),
                {'id': 's2_empty', 'label': 's2_empty', 'type': 'frame', 'dataSource': 'csv'},
                _make_data_dest_node('s2_dest_dead', 's2_empty'),
            ],
            'ports': [[{'type': 'frame', 'label': 's2_in_ok', 'nodeId': 's2_in_ok'}], []],
            'params': [],
        }
        DatumFinder.registry['sub2-uuid'] = Flow(None, 'sub2-uuid', 'sub2', FlowData(sub2_json), self.store)

        sub1_json = {
            'label': 'sub1',
            'nodes': [
                {'id': 's1_in', 'label': 's1_in', 'type': 'frame', 'dataSource': 'csv'},
                {
                    'id': 'call_s2',
                    'label': 'call_s2',
                    'type': 'flow',
                    'uuid': 'sub2-uuid',
                    'args': {},
                    'srcs': {'s2_in_ok': 's1_in'},
                    'dsts': {},
                },
            ],
            'ports': [[{'type': 'frame', 'label': 's1_in', 'nodeId': 's1_in'}], []],
            'params': [],
        }
        DatumFinder.registry['sub1-uuid'] = Flow(None, 'sub1-uuid', 'sub1', FlowData(sub1_json), self.store)

        main_json = {
            'label': 'main_nested',
            'nodes': [
                _make_datasource_subflow_node('gen', 'D1', rows=2),
                {'id': 'D1', 'label': 'D1', 'type': 'frame', 'dataSource': 'csv'},
                {
                    'id': 'call_s1',
                    'label': 'call_s1',
                    'type': 'flow',
                    'uuid': 'sub1-uuid',
                    'args': {},
                    'srcs': {'s1_in': 'D1'},
                    'dsts': {},
                },
            ],
            'ports': [[], []],
            'params': [],
        }

        flow = Flow(None, 'main-nested', 'main_nested', FlowData(main_json), self.store)
        job = await aexecute(FlowCommand(flow), {}, {})
        outs = self._extract_outs(job)

        self.assertEqual(outs, {'s2_in_ok': [['1'], ['2']]})

    async def test_direct_main_flow_inputs_argument_reaches_datadest(self):
        """
        メインフローのinputs引数から直接データが供給される入力Portのデータデストは実行され、
        未供給の入力Portに繋がるデータデストは除外されること
        """
        from streamcat.store import Flow, FlowData
        from streamcat.engine import aexecute, FlowCommand

        flow_json = {
            'label': 'direct_inputs',
            'nodes': [
                {'id': 'in_ok', 'label': 'in_ok', 'type': 'frame', 'dataSource': 'csv'},
                _make_data_dest_node('o1', 'in_ok'),
                {'id': 'in_missing', 'label': 'in_missing', 'type': 'frame', 'dataSource': 'csv'},
                _make_data_dest_node('o2', 'in_missing'),
            ],
            'ports': [
                [
                    {'type': 'frame', 'label': 'in_ok', 'nodeId': 'in_ok'},
                    {'type': 'frame', 'label': 'in_missing', 'nodeId': 'in_missing'},
                ],
                [],
            ],
            'params': [],
        }

        flow = Flow(None, 'flow-inputs', 'direct_inputs', FlowData(flow_json), self.store)
        job = await aexecute(FlowCommand(flow), {}, {'in_ok': [['X'], ['Y']]})
        outs = self._extract_outs(job)

        self.assertEqual(outs, {'in_ok': [['X'], ['Y']]})

    async def test_circular_flow_still_raises_recursion_error(self):
        """
        循環参照するフローでは従来通りRecursionErrorが送出されること
        """
        import contextlib
        import io
        from streamcat.store import Flow, FlowData
        from streamcat.engine import aexecute, FlowCommand

        circular_json = {
            'label': 'circle',
            'nodes': [
                {'id': 'd1', 'label': 'd1', 'type': 'frame', 'dataSource': 'csv'},
                {
                    'id': 'c1',
                    'label': 'c1',
                    'type': 'command',
                    'commandId': 'mcut',
                    'args': {},
                    'srcs': {'i': 'd2'},
                    'dsts': {'o': 'd1'},
                },
                {'id': 'd2', 'label': 'd2', 'type': 'frame', 'dataSource': 'csv'},
                {
                    'id': 'c2',
                    'label': 'c2',
                    'type': 'command',
                    'commandId': 'mcut',
                    'args': {},
                    'srcs': {'i': 'd1'},
                    'dsts': {'o': 'd2'},
                },
            ],
            'ports': [[], []],
            'params': [],
        }

        flow = Flow(None, 'flow-circle', 'circle', FlowData(circular_json), self.store)
        vis_args = {'d1': {'args': {'visualizer': 'csvtohtmltable', 'offset': 0, 'limit': 10}}}
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(RecursionError):
                await aexecute(FlowCommand(flow), {'vis': vis_args}, {})


if __name__ == '__main__':
    unittest.main()
