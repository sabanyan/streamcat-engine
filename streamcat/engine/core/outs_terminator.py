from .. import FlowCommand
from ..elements import Point, Points, FlowPort

class OutsTerminator:
    """
    RunsコマンドとActivityコマンドを付加する
    """
    def __init__(self, flow_cmd:FlowCommand, flow, datum_finder, lock_uuid:str, activity) -> None:
        from .appenders import (
            CacheDataDestAppender,
            VisDataDestAppender,
            ActivityDataDestAppender,
            RunsCommandAppender
        )

        # Appenders
        self._runs_command_appender = RunsCommandAppender()
        self._activity_data_dest_appender = ActivityDataDestAppender(activity)

        # Appenders
        start_at = self._activity_data_dest_appender.activity._start_at
        self._cache_data_dest_appender = CacheDataDestAppender(flow, datum_finder, lock_uuid, start_at)
        self._vis_data_dest_appender = VisDataDestAppender()

        # FlowCommand
        self._flow_cmd = flow_cmd

    def terminate(self, vis_args:dict, use_cache:bool=False, inputs:dict=None):
        # サブフローの場合、フロー出力PointへのSaverコマンド等の付加をしない
        # また、キャッシュの出力処理もしない
        if not self._flow_cmd.is_main:
            return

        # プレビューを取得するPoint
        vis_ids = vis_args.keys()
        is_vis = len(vis_ids) > 0

        # outs出力処理
        if is_vis:
            # Vis出力PointにVisコマンド、RunsコマンドとActivityコマンドを付加する
            self._terminate_for_vizs(self._flow_cmd, vis_args, vis_ids, inputs)
        else:
            # フロー出力PointにRunsコマンドとActivityコマンドを付加する
            self._terminate_for_exec(self._flow_cmd, inputs)

        # キャッシュを利用する指定がされていれば、キャッシュデータデストを付加する
        if use_cache:
            # キャッシュ出力=ONのPointにキャッシュデータデストを付加する
            # ・サブフロー内ではキャッシュは作成しない
            # ・is_outかつis_cacheなPointにも対応できるよう
            #   データデストを付加した後にキャッシュデータデストを付加すること
            self._append_cache_saver_cmds(self._flow_cmd, inputs)

    def _terminate_for_vizs(self, flow_cmd:FlowCommand, vis_args:dict, vis_ids:list[str], inputs:dict=None):
        """
        Vis出力PointにVisコマンド、RunsコマンドとActivityコマンドを付加する
        """
        # プレビューの結果を得るのに不要なコマンドをInvokerでrun()させない為
        # メインフローの全ての出力Portを閉じる
        # (_search_invokable_steps()では出力Portを起点に実行すべきコマンドを探す)
        flow_cmd.o_ports.clear()

        # プレビュー実行の場合、実行結果情報を保存しない
        self._activity_data_dest_appender.set_is_vis()

        for original_out_point in [flow_cmd.points[pid] for pid in vis_ids]:
            # データソースに到達しないPointはプレビュー対象から除外する
            if not self._can_reach_datasource(flow_cmd, original_out_point, inputs):
                continue
            # Visualizerコマンドのための前処理コマンドを付加する
            o_point, u_point = self._vis_data_dest_appender.do_append(flow_cmd, original_out_point, vis_args)
            # Runsコマンドを付加する
            o_point, u_point = self._runs_command_appender.do_append(flow_cmd, o_point, u_point)
            # Visualizeコマンドを付加する
            vis_arg = vis_args.get(original_out_point.id)
            out_point = self._vis_data_dest_appender.do_append_after_runs(flow_cmd, o_point, u_point, vis_arg)
            # Activity Stepを付加する
            out_point = self._activity_data_dest_appender.do_append(flow_cmd, out_point, original_out_point)
            # Activity_pointを出力Pointに設定する
            out_point and flow_cmd.open_o_port(FlowPort(out_point.id, 'outs', out_point))

    def _terminate_for_exec(self, flow_cmd:FlowCommand, inputs:dict=None):
        """
        フロー出力PointにRunsコマンドとActivityコマンドを付加する
        """
        # 実行結果情報をライブラリに保存する
        self._activity_data_dest_appender.save_activity()

        # issue#33への対応: データソースに到達しない出力Portを除外する
        for relayed_port in list(flow_cmd.relayed_o_ports):
            if not self._can_reach_datasource(flow_cmd, relayed_port.point, inputs):
                flow_cmd.relayed_o_ports.remove_by_point(relayed_port.point)
                flow_cmd.o_ports.remove_by_point(relayed_port.point)
        for o_port in list(flow_cmd.o_ports):
            if not self._can_reach_datasource(flow_cmd, o_port.point, inputs):
                flow_cmd.o_ports.remove_by_point(o_port.point)

        # SaverCommandとそのサブクラスのコマンドの出力Pointに、Runs StepとActivity Stepを付加する
        for original_out_point in [p.point for p in flow_cmd.relayed_o_ports]:
            # データデストの入力Pointを取得する、取得できない場合はSaverCommandの出力Pointを用いる
            src_point_of_data_dst = self._get_src_point_of_data_dst(flow_cmd.points, original_out_point) or original_out_point
            # Runs Stepを付加する
            out_point, none_point = self._runs_command_appender.do_append(flow_cmd, original_out_point)
            # Activity Stepを付加する
            out_point = self._activity_data_dest_appender.do_append(flow_cmd, out_point, src_point_of_data_dst)
            # 出力Point設定を元のPointからActivity_pointに変更する
            flow_cmd.o_ports.remove_by_point(original_out_point)
            out_point and flow_cmd.open_o_port(FlowPort(out_point.id, 'outs', out_point))

        # SaverCommandとそのサブクラスのコマンドが存在しない場合でも、Activity Stepを付加する
        if len(flow_cmd.o_ports) == 0:
            out_point = self._activity_data_dest_appender.make_activity_point(flow_cmd, 'activity_0')
            flow_cmd.open_o_port(FlowPort(out_point.id, 'outs', out_point))

    def _append_cache_saver_cmds(self, flow_cmd:FlowCommand, inputs:dict=None):
        """
        キャッシュ出力=ONのPointにキャッシュデータデストを付加する
        """
        for cache_point in [p for p in flow_cmd.points if p.makeCache]:
            # データソースに到達しないPointにはキャッシュデータデストを付加しない
            if not self._can_reach_datasource(flow_cmd, cache_point, inputs):
                continue
            # Cache Stepを挿入する
            out_point, frame_point = self._cache_data_dest_appender.do_append(flow_cmd, cache_point)

            # 
            # TODO: エラー発生時にdtor()でCacheフレームを削除する為、CacheSaverのPort(u)をActivityコマンドに繋げたが
            # そうすると、プレビュー実行に関係のないコマンドのrun()が実行されてしまう
            # 解決方法は、やはりNysolModule.contextにCacheフレームを格納してActivityコマンドにまで渡すことだろう
            # 全てのコマンドでNysolModuleインスタンスを使い回すための修正が必要になる
            # 
            # # Activity Stepを付加する
            # out_point = self._activity_data_dest_appender.do_append(flow_cmd, frame_point, cache_point)
            # # Activity_pointを出力Pointに設定する
            # out_point and flow_cmd.open_o_port(FlowPort(out_point.id, 'outs', out_point))

    def _can_reach_datasource(self, flow_cmd:FlowCommand, point:Point, inputs:dict=None, parent_ctx:tuple=None) -> bool:
        """
        指定されたPointからフロー構造を逆に辿って、データソースに到達する場合はTrueを返す
        """
        if point is None:
            return False

        # サブフローの入力Portに紐づくPointの場合は、親フロー側の接続元Pointから逆に辿る
        if not flow_cmd.is_main and flow_cmd.i_ports.exists_by_point(point):
            if parent_ctx is None:
                return False
            parent_flow_cmd, caller_step, grand_parent_ctx = parent_ctx
            sub_i_ports = [i_port for i_port in flow_cmd.i_ports if i_port.point == point]
            for sub_i_port in sub_i_ports:
                parent_points = [p for p in parent_flow_cmd.points if p.dst_tubes.have_tube(sub_i_port, caller_step)]
                if len(parent_points) == 0:
                    return False
                if not all(self._can_reach_datasource(parent_flow_cmd, p, inputs, grand_parent_ctx) for p in parent_points):
                    return False
            return True

        # Pointに既にデータ(リテラル値やStore等)が格納されている場合はデータソースに到達している
        if point.datum is not None:
            return True

        # メインフローの入力Portに対してinputs引数で直接データが渡されている場合
        if flow_cmd.is_main and inputs:
            for i_port in flow_cmd.i_ports:
                if i_port.point == point and inputs.get(i_port.label) is not None:
                    return True

        # Pointへ出力するコマンド(またはサブフロー)のTubeを取得する
        src_tube = point.src_tubes.find_command_tube()
        if src_tube is None:
            return False

        step = src_tube.step
        if step.is_flow:
            # サブフローの場合、対応する出力PortのPointからサブフロー内を逆に辿る
            sub_flow_cmd:FlowCommand = step.command
            sub_o_port = sub_flow_cmd.o_ports.get(src_tube.port.label)
            if sub_o_port is None:
                return False
            next_ctx = (flow_cmd, step, parent_ctx)
            return self._can_reach_datasource(sub_flow_cmd, sub_o_port.point, inputs, next_ctx)
        else:
            # 通常コマンドの場合、接続されている全ての入力Pointがデータソースに到達することを確認する
            prev_points = {q for q in flow_cmd.points if q.dst_tubes.have_step(step)}
            if len(prev_points) == 0 and len(step.command.i_ports) > 0 and all(p.label != '*' for p in step.command.i_ports):
                return False
            return all(self._can_reach_datasource(flow_cmd, q, inputs, parent_ctx) for q in prev_points)

    def _get_src_point_of_data_dst(self, flow_points:Points, dst_point_of_data_dst:Point) -> Point:
        """
        データデストの入力Pointを取得する、取得できない場合はNoneを返す
        """
        # 出力PointからCommandに紐づくTubeを取得する
        src_tube = dst_point_of_data_dst.src_tubes.find_command_tube()
        if src_tube is None:
            return None

        if src_tube.step.is_datadst:
            # 出力Pointに紐づくCommandがデータデストの場合
            # そのデータデストの入力Pointを取得する
            for point in flow_points:
                if point.dst_tubes.have_step(src_tube.step):
                    return point
            # データデストの入力Pointが取得できなかった場合はNoneを返す
            return None

        elif src_tube.step.is_flow:
            # 出力Pointに紐づくCommandがデータデスト以外のフローの場合
            # そのフローの出力ポートに紐づくフロー出力Pointを取得する
            sub_flow_cmd = src_tube.step.command
            for flow_port in sub_flow_cmd.o_ports:
                if flow_port == src_tube.port:
                    # フロー出力Point
                    dst_point_of_sub_flow_cmd = flow_port.point
                    break
            # フロー出力Pointが取得できなかった場合はNoneを返す
            if dst_point_of_sub_flow_cmd is None:
                return None
            # サブフロー内へデータデストを探しに行く
            return self._get_src_point_of_data_dst(sub_flow_cmd.points, dst_point_of_sub_flow_cmd)

        else:
            # 出力Pointに紐づくCommandがフローでない場合はNoneを返す
            return None
