# -*- coding: utf-8 -*-
from typing import List, Optional

from pydantic import BaseModel, Field

class LoginIn(BaseModel):
    username: str
    password: str


class ChangePasswordIn(BaseModel):
    old_password: str
    new_password: str


class ProductIn(BaseModel):
    name: str
    spec_kg: float = Field(gt=0)
    standard: str = "GB/T1354-2018"
    eagle_mark: bool = False
    quality_grade: str = "优质一等"


class ProductBatchIn(BaseModel):
    name: str
    spec_kg_list: List[float] = Field(default_factory=list)
    standard: str = "GB/T1354-2018"
    eagle_mark: bool = False
    quality_grade: str = "优质一等"


class UserIn(BaseModel):
    username: str
    display_name: str = ""
    password: str
    role: str


class ResetPasswordIn(BaseModel):
    new_password: str


class RawInboundIn(BaseModel):
    inbound_date: str = ""
    variety_id: int
    farmer_name: str
    id_card: str = ""
    phone: str = ""
    address: str = ""
    gross_weight: float = Field(gt=0)
    tare_weight: float = Field(ge=0)
    unit_price: float
    manager: str = ""
    handler: str = ""
    buyer: str = ""
    remark: str = ""
    confirm_duplicate_tare: bool = False
    confirm_over_40: bool = False
    split_group: Optional[str] = None
    split_car_no: Optional[int] = None
    split_car_total: Optional[int] = None
    split_amount: Optional[float] = None


class VarietyIn(BaseModel):
    name: str
    yield_rate: float


class VarietyUpdateIn(BaseModel):
    name: Optional[str] = None
    yield_rate: Optional[float] = None
    active: Optional[bool] = None


class ProductUpdateIn(BaseModel):
    name: Optional[str] = None
    spec_kg: Optional[float] = None
    standard: Optional[str] = None
    eagle_mark: Optional[bool] = None
    quality_grade: Optional[str] = None
    active: Optional[bool] = None


class CustomerIn(BaseModel):
    name: str
    sales_region: str
    contact: str = ""
    phone: str = ""
    address: str = ""
    remark: str = ""
    active: bool = True


class CustomerUpdateIn(BaseModel):
    name: Optional[str] = None
    sales_region: Optional[str] = None
    contact: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    remark: Optional[str] = None
    active: Optional[bool] = None


class StandardIn(BaseModel):
    name: str
    quality_grade: str = ""
    basis: str = ""


class StandardUpdateIn(BaseModel):
    name: Optional[str] = None
    quality_grade: Optional[str] = None
    basis: Optional[str] = None


class UserUpdateIn(BaseModel):
    display_name: Optional[str] = None
    role: Optional[str] = None
    enabled: Optional[bool] = None


class UsageIn(BaseModel):
    raw_variety_id: int
    raw_lot_id: Optional[int] = None
    input_qty: Optional[float] = None
    ratio_percent: Optional[float] = None


class ProductionIn(BaseModel):
    product_id: int
    production_date: str = ""
    batch_no: str = ""
    quality_manager: str = ""
    finished_tons: float = Field(gt=0)
    remark: str = ""
    usages: List[UsageIn] = Field(default_factory=list)
    auto_inspection_report: bool = False


class OrderItemIn(BaseModel):
    finished_lot_id: int
    bags: float
    unit_price: float
    remark: str = ""


class OrderIn(BaseModel):
    sales_region: str
    customer_name: str
    contact: str = ""
    phone: str = ""
    order_date: str = ""
    handler: str = ""
    keeper: str = ""
    remark: str = ""
    items: List[OrderItemIn]


class CombinedExportIn(BaseModel):
    order_ids: List[int]


class ConfirmIn(BaseModel):
    confirm: bool = False


class RestoreIn(BaseModel):
    file: str


class VoidIn(BaseModel):
    reason: str = ""


class ScrapRequestIn(BaseModel):
    request_type: str
    action: str = ""
    target_id: int
    reason: str = ""


class RawScrapIn(BaseModel):
    raw_lot_id: int
    qty: float
    reason: str = ""


class RawScrapRevertIn(BaseModel):
    reason: str = ""


# 维持拆分前 OpenAPI 组件名 main__VoidIn（与 inspection_api.VoidIn 同名冲突，FastAPI 用 __module__ 做组件名前缀）
VoidIn.__module__ = 'main'
