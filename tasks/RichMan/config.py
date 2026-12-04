# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from datetime import timedelta, datetime
from enum import Enum
from pydantic import BaseModel, Field

from tasks.Component.config_scheduler import Scheduler
from tasks.Component.config_base import ConfigBase, DateTime, dynamic_hide
from tasks.RichMan.mall.shikigami_map import SHIKIGAMI_NAMES
from tasks.Utils.config_enum import DemonClass


# 寄售屋可购买的式神（GUI 下拉框选项）
# 由 tasks/RichMan/mall/shikigami_map.py 的 SHIKIGAMI_NAMES 动态生成 ——
# 新增式神只需改那一处，这里会自动跟上，避免两处名单不一致。
ConsignShikigami = Enum(
    'ConsignShikigami',
    [(name, name) for name in SHIKIGAMI_NAMES],
    type=str,
)


class ThousandThings(BaseModel):
    # 千物宝箱
    enable: bool = Field(title='Enable', default=False)
    earn_money: bool = Field(title='Earn Money', default=False, description='earn_money_help')
    mystery_amulet: bool = Field(title='Mystery Amulet', default=False)
    black_daruma_fragment: bool = Field(title='Black Daruma Fragment', default=False)
    ap: bool = Field(title='AP', default=False, description='ap_help')


class Consignment(BaseModel):
    # 寄售屋
    enable: bool = Field(title='Enable', default=False)
    buy_sale_ticket: bool = Field(title='Buy Sale Ticket', default=False, description='buy_sale_ticket_help')
    # 购买指定式神碎片
    buy_shikigami: bool = Field(
        title='Buy Shikigami', default=False,
        description='购买指定式神碎片：进寄售屋「购买」的「式神碎片」标签，找到该式神后买第一行寄售',
    )
    shikigami_name: ConsignShikigami = Field(
        title='Shikigami', default=ConsignShikigami(SHIKIGAMI_NAMES[0]),
        description='要购买碎片的目标式神',
    )


class Scales(BaseModel):
    # 密卷屋 蛇皮
    enable: bool = Field(title='Enable', default=False)
    orochi_scales: int = Field(title='Orochi Scales', default=40, description='orochi_scales_help')
    demon_souls: int = Field(title='Demon Souls', default=50, description='demon_souls_help')
    demon_class: DemonClass = Field(title='DemonClass', default=DemonClass.TSUCHIGUMO, description='demon_class_help')
    demon_position: int = Field(title='Demon Position', default=1, description='demon_position_help')
    picture_book_scrap: int = Field(title='Picture Book Scrap', default=30, description='picture_book_scrap_help')
    enable_book_auto: bool = Field(title='Enable Book Auto', default=False, description='enable_book_auto_help')
    picture_book_rule: str = Field(title='Picture Book Rule', default='auto', description='picture_book_rule_help')


class SpecialRoom(BaseModel):
    # 杂货铺 特殊购买
    enable: bool = Field(title='Enable', default=False)
    totem_pass: bool = Field(title='Totem Pass', default=False)
    medium_bondling_discs: int = Field(title='Medium Bondling Discs', default=0, description='medium_bondling_discs_special')
    low_bondling_discs: int = Field(title='Low Bondling Discs', default=0, description='low_bondling_discs_special')


class HonorRoom(BaseModel):
    # 杂货铺 荣誉购买
    enable: bool = Field(title='Enable', default=False)
    mystery_amulet: bool = Field(title='Mystery Amulet', default=False, description='mystery_amulet_help_honor')
    black_daruma_scrap: bool = Field(title='Black Daruma Scrap', default=False, description='black_daruma_scrap_help_honor')
    season_six_star_soul: bool = Field(
        title='Season Six Star Soul',
        default=False,
        description='默认买十个',
    )


class FriendshipPoints(BaseModel):
    # 杂货铺 友情点
    enable: bool = Field(title='Enable', default=False)
    white_daruma: bool = Field(title='White Daruma', default=False)
    red_daruma: int = Field(title='Red Daruma', default=0)
    broken_amulet: int = Field(title='Broken Amulet', default=0)


class MedalRoom(BaseModel):
    # 杂货铺 勋章购买
    enable: bool = Field(title='Enable', default=False)
    black_daruma: bool = Field(title='Black Daruma', default=False)
    mystery_amulet: bool = Field(title='Mystery Amulet', default=False)
    ap_100: bool = Field(title='AP 100', default=False)
    random_soul: bool = Field(title='Random Soul', default=False)
    white_daruma: bool = Field(title='White Daruma', default=False)
    challenge_pass: int = Field(title='Challenge Pass', default=0, description='challenge_pass_help')
    red_daruma: int = Field(title='Red Daruma', default=0)
    broken_amulet: int = Field(title='Broken Amulet', default=0)


class Charisma(BaseModel):
    # 杂货铺 魅力购买
    enable: bool = Field(title='Enable', default=False)
    black_daruma_scrap: bool = Field(title='Black Daruma Scrap', default=False)
    mystery_amulet: bool = Field(title='Mystery Amulet', default=False)


class Shrine(BaseModel):
    # 神社 神龛
    enable: bool = Field(title='Enable', default=False)
    black_daruma: bool = Field(title='Black Daruma', default=False)
    white_daruma_five: bool = Field(title='White Daruma Five', default=False)
    white_daruma_four: bool = Field(title='White Daruma Four', default=False)


class Bondlings(BaseModel):
    # 契灵商店 契忆
    enable: bool = Field(title='Enable', default=False)
    random_soul: int = Field(title='Random Soul', default=0, description='random_soul_help')
    bondling_stone: int = Field(title='Bondling Stone', default=0, description='bondling_stone_help')
    high_bondling_discs: int = Field(title='High Bondling Discs', default=0, description='high_bondling_discs_help')
    medium_bondling_discs: int = Field(title='Medium Bondling Discs', default=0, description='medium_bondling_discs_help')


class GuildStore(BaseModel):
    # 寮商店
    enable: bool = Field(title='Enable', default=False)
    honor_gift: bool = Field(default=False)
    mystery_amulet: bool = Field(title='Mystery Amulet', default=False)
    black_daruma_scrap: bool = Field(title='Black Daruma Scrap', default=False)
    skin_ticket: int = Field(title='Skin Ticket', default=0, description='skin_ticket_help')


class ItachiCoinShop(BaseModel):
    # 鼬乐币商店（娱乐页 → 鼬乐园）
    itachi_coin_buy_jade: bool = Field(
        title='购买鼬乐礼盒',
        default=False,
        description='用鼬乐币买掉前排自动前移的鼬乐礼盒，每次最多 3 个；'
                    '鼬乐币不足或奖励弹窗认不出就停手',
    )


class RichMan(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    itachi_coin_shop: ItachiCoinShop = Field(
        title='鼬乐币商店',
        default_factory=ItachiCoinShop,
    )
    special_room: SpecialRoom = Field(default_factory=SpecialRoom)
    honor_room: HonorRoom = Field(default_factory=HonorRoom)
    friendship_points: FriendshipPoints = Field(default_factory=FriendshipPoints)
    medal_room: MedalRoom = Field(default_factory=MedalRoom)
    charisma: Charisma = Field(default_factory=Charisma)

    thousand_things: ThousandThings = Field(default_factory=ThousandThings)
    consignment: Consignment = Field(default_factory=Consignment)
    scales: Scales = Field(default_factory=Scales)
    bondlings: Bondlings = Field(default_factory=Bondlings)
    shrine: Shrine = Field(default_factory=Shrine)
    guild_store: GuildStore = Field(default_factory=GuildStore)
