"""固定 repository 文档类型。人物、物件、地点和关系共用实际运行状态的字段定义。"""
from typing import Annotated, Literal
from pydantic import Field, RootModel, field_validator
from inputs.state_fields import ID, Text, StrictRecord, record, Character, Object, Relation, Location, ActionTerm, Position


class Inherit(StrictRecord):
    inherit: Literal[True] = Field(description='固定标记 true：本次不更新该属性，继承前态；不属于故事状态。')

    @field_validator('inherit', mode='before')
    @classmethod
    def exact_marker(cls, value):
        if value is not True:
            raise ValueError('继承标记必须为布尔 true')
        return value


RoleInfo=record('RoleInfo',[
 ('role_code',ID,'人物稳定编号。'),('role_name',Text,'中性化档案名称。'),('gender',Text|None,'档案已有的性别信息。'),
 ('nickname',Text|None,'称呼和使用者。'),('personality',Text|None,'相对稳定倾向，不是强制行为。'),
 ('profile',Text|None,'经历、技能形成经历及生活基础，标明成立阶段；当前掌握情况以人物状态 current_skills 为准，不写未来命运。')])
ObjectInfo=record('ObjectInfo',[
 ('object_code',ID,'物件稳定编号。'),('object_name',Text,'中性名称。'),('aliases',list[Text],'其他称呼。'),
 ('description',Text|None,'物件是什么及稳定材质构成；当前损坏另记状态。'),('function',Text|None,'通常用途和一般使用条件。')])
LocationInfo=record('LocationInfo',[
 ('location_code',ID,'地点稳定编号。'),('location_name',Text,'中性名称。'),('description',Text|None,'地点性质及稳定特征。'),
 ('parent_location_id',ID|None,'所属上级地点，如房间所属宅院。'),('spatial_layout',Text|None,'内部空间及相对位置。'),
 ('facilities',list[Text]|None,'固定设施及其用途，当前是否可用另记状态。'),('access_routes',list[Text]|None,'与其他地点连接的道路和出入口，明确方向。'),
 ('visibility_conditions',list[Text]|None,'稳定遮蔽和视听条件；不据此推定人物实际看见。')])
General=record('General',[
 ('description',Text|None,'时代、地理及社会背景概述。'),('livelihood_conditions',list[Text]|None,'通用谋生方式及生活供给条件。'),
 ('social_structure',list[Text]|None,'社会身份、地位及资源分配背景。'),('communication_practices',list[Text]|None,'消息传播渠道及交通联系。')])
Setting=record('Setting',[
 ('setting_id',ID,'设定稳定编号，规则和组织可被状态引用。'),('kind',Literal['custom','rule','organization','concept','other'],'风俗、规则、组织、概念或其他。'),
 ('term',Text,'设定名称。'),('definition',Text|None,'该设定是什么；仅存定义，不承接杂项事实。'),
 ('practices',list[Text]|None,'习俗做法、制度程序或组织通常活动。'),('applicability',list[Text]|None,'通常适用于何人何地何事；当前实施范围另记状态。'),
 ('belief_attribution',list[Text]|None,'相关说法由谁相信或主张；不把信仰变成客观世界规律。')])
NodeTime=record('NodeTime',[
 ('relative',Text,'故事实际发生时序。'),('exact_start',Text|None,'有据起始时刻。'),('exact_end',Text|None,'有据结束时刻。'),('duration',Text|None,'有据持续时长，不自动造成状态变化。')])
Node=record('Node',[
 ('node_id',ID,'节点编号及文件目录。'),('order',int,'从 1 连续的节点序号。'),('node_name',Text,'中性阶段名。'),
 ('time',NodeTime,'阶段时间。'),('interval_from_previous',Text|None,'与前节点间隔；第一节点为空。')])
Timeline=record('Timeline',[('source',ID,'中性输入包身份，与根目录一致。'),('nodes',list[Node],'按 order 排列的非空节点。')])
Participant=record('Participant',[('role_code',ID,'实际参与者编号。'),('original_goal',Text|None,'参考事件中的人物目标，不直接写进人物记忆。')])
Event=record('Event',[
 ('task_id',ID,'事件稳定编号。'),('todo',Text,'需要模拟的事件与处境，不规定全部动作台词。'),('time',Text|None,'组内时间说明。'),
 ('participants',list[Participant],'实际参与者，不包括仅被谈论的人。'),('location_ids',list[ID],'事件关联地点。'),('object_ids',list[ID],'事件关联物件。'),
 ('required_results',list[Text],'必要结果；供目标审核，不代替人物过程。')])
KINDS={
 'characters':('character_states','character_changes','role_id',Character),
 'objects':('object_states','object_changes','object_id',Object),
 'locations':('location_states','location_changes','location_id',Location),
 'relations':('relationship_states','relationship_changes',None,Relation),
}
snapshot_fields=[('node_id',ID,'当前节点编号。'),('previous_node_id',ID|None,'上一节点编号；首节点为 null。')]
change_fields=[]
for kind,(snapshot_name,change_name,identifier,model) in KINDS.items():
 snapshot_fields.append((snapshot_name,list[model] if identifier is None else dict[ID,model],f'节点入口已成立的{kind}状态；不写未来变化。'))
 identities=['subject_role_id','related_role_id','relationship_type'] if identifier is None else []
 values=record(model.__name__+'AfterValues',[(k,f.rebuild_annotation()|Inherit,'填 {"inherit": true} 表示本次不改；其他内容均为实际写入的后态。null 只用于原属性允许的未知值，数组 [] 表示明确写入空数组；结构化属性按自身格式表示未知。'+f.description) for k,f in model.model_fields.items() if k not in identities])
 outer=[(k,model.model_fields[k].rebuild_annotation(),model.model_fields[k].description) for k in identities] if identifier is None else [(identifier,ID,'被更新对象的稳定编号。')]
 if identifier is None:
  outer.append(('operation',Literal['add','update','remove'],'新增、修改或删除关系；新增必须给出全部后态，删除的 after_values 全填继承标记，不写入任何属性。'))
 change=record(model.__name__+'Change',outer+[
  ('after_values',values,'全套属性键必写：继承项填 {"inherit": true}，更新项直接填后态值。嵌套对象或数组整体更新，不在内部混用继承标记。修改时至少一项实际更新；删除关系时不更新属性。变化原因由所属事件组承载。')])
 change_fields.append((change_name,list[change],f'本事件组造成的{kind}变化；没有变化时为空数组。'))
Snapshot=record('StateBefore',snapshot_fields)
Changes=record('StateChanges',change_fields)
Group=record('Group',[('group_id',ID,'事件组编号。'),('order',int,'节点内从 1 连续的组顺序。'),('events',list[Event],'共享同一前态的非空事件数组。'),('state_changes',Changes,'本组造成的状态变化；与节点入口快照分开表达。')])
TodoList=record('TodoList',[('node_id',ID,'所属节点编号。'),('todolist',list[Group],'按顺序模拟的事件组。')])
Locations=RootModel[dict[ID,LocationInfo]]
FILE_MODELS={'role-info':RoleInfo,'object-info':ObjectInfo,'locations':Locations,'general':General,'setting':Setting,'timeline':Timeline,'state-before':Snapshot,'todolist':TodoList}
