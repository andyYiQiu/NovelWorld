"""四类状态字段沿用 repository 的严格类型。"""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, RootModel, create_model, field_validator

Text = Annotated[str, Field(min_length=1)]
ID = Annotated[str, Field(pattern=r'^[A-Za-z][A-Za-z0-9_]*$')]

def record(name, fields):
    return create_model(name, __base__=StrictRecord, **{k:(t,Field(description=d)) for k,t,d in fields})

class StrictRecord(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,allow_inf_nan=False)

# 全局唯一编号直接引用；null 未知，[] 有据确认没有。
Position=record('Position',[
 ('location_id',ID|None,'当前地点编号；未知为 null。'),
 ('position_within_place',Text|None,'地点内部位置；不记录其他事实。')])
UseControl=record('UseControl',[
 ('entity_id',ID,'使用或支配地点的人物或组织编号。'),
 ('relationship',Text,'与地点的具体联系，如居住、拥有、占用或控制；不得互相推定。')])
Quantity=record('Quantity',[('amount',float|Text|None,'当前数量或有据概数，0 不等于未知。'),('unit',Text|None,'该数量的单位。')])
ActionTerm=record('ActionTermState',[
 ('term_type',Literal['eligibility','permission','prohibition','obligation','confinement'],'当前资格、许可、禁止、义务或拘束。'),
 ('governed_action',Text,'具体行动及有据的适用、解除条件；不要求补齐制度程序。'),
 ('related_entity_ids',list[ID],'涉及的地点、物品或人物编号；无需另套范围对象。'),
 ('authority_ids',list[ID]|None,'施加或认可者编号；null 未知，[] 确认无特定主体。')])

Character=record('CharacterState',[
 ('age',Text|None,'当前年龄或年龄段。'),('current_name',Text|None,'该时点现用姓名。'),('current_aliases',list[Text]|None,'当前使用的别称。'),
 ('gender',Text|None,'当前有据性别信息。'),('life_status',Literal['alive','dead','not_born','unknown'],'生死或尚未出生状态。'),
 ('current_roles',list[Text]|None,'当前身份和职责；实际权利义务另由关系或行动条款记录。'),('position',Position,'当前所在位置。'),
 ('physical_conditions',list[Text]|None,'当前身体状况，有据记录伤病、疲劳、部位、程度或症状，不要求逐项填写；不凭表现推断诊断。null 未知，[] 有据确认无异常。'),
 ('action_capabilities',list[Text]|None,'当前身体能完成的行动及身体限制；不记录技能掌握、社会许可或个人意愿，不仅凭伤病推定行动后果。'),
 ('current_skills',list[Text]|None,'此刻已掌握的劳动、生活或专业技能及有据熟练程度；学习、遗忘或失去掌握时更新，暂时身体受限不等于失去技能。null 未知，[] 有据确认没有。'),
 ('appearance',Text|None,'可观察的身体外貌。'),('clothing',list[Text]|None,'当前衣着；被登记为物件时同时用物件 ID 管理其归属。'),
 ('action_terms',list[ActionTerm],'该人物当前成立的资格、许可、禁止、义务和拘束；结束的条款从完整列表移除；不自动意味着本人知情或一定服从。')])
Object=record('ObjectState',[
 ('owner_ids',list[ID]|None,'所有者编号；null 未知，[] 确认无主；不等于保管人。'),
 ('custodian_ids',list[ID]|None,'实际持有或保管者编号；null 未知，[] 确认无人保管。'),
 ('position',Position,'当前位置。'),('container_id',ID|None,'所在容器物品编号；null 未知。'),
 ('physical_condition',Text|None,'当前物理状况，包括有据的破损、污染、开闭锁封或加工状况；不要求逐项填写。'),
 ('functional_availability',Text|None,'当前能否使用及已知功能限制；不能只凭外观推断。'),
 ('quantity',Quantity|None,'当前数量及单位。'),
 ('use_conditions',list[Text]|None,'使用该物品的许可、限制及条件；不重复物理状况。')])
Location=record('LocationState',[
 ('physical_condition',Text|None,'地点及设施的客观物理状况，包括完好程度、开闭锁封、道路通畅程度、积水、坍塌与障碍；不记录用途或社会许可。'),
 ('use_and_control',list[UseControl]|None,'有据的使用与支配联系；null 未知，[] 确认无人使用或支配。'),
 ('uses_and_conditions',list[Text]|None,'地点用途、可进行的活动及使用限制；不拆成当前用途与服务能力。'),
 ('environmental_conditions',list[Text]|None,'该地点当前天气、光照、声音等条件；区域共同条件存上级地点。更新为完整列表，结束的条件从列表移除。')])
Relation=record('RelationState',[
 ('subject_role_id',ID,'关系描述的起点人物。'),('related_role_id',ID,'另一端人物。'),('relationship_type',Text,'另一端相对于起点的关系，如雇主。'),
 ('interaction_pattern',list[Text]|None,'当时有据的亲近、疏远、合作、回避或对立等相处方式；可记录已表达的单方态度但须写明归属，不推断未表达的信任、感情或双方共识。'),
 ('practical_ties',list[Text]|None,'双方现实的利益、依赖、资源安排、责任联系及具体争议；明确谁依赖谁、谁对谁负何责任。具体行动义务以人物 action_terms 为准，此处不重复其条款。')])


