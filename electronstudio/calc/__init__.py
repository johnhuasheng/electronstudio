"""电路计算器集合。"""
from . import analog, basic, embeddedc, pcb, powerel
from .engine import Calc, Ctx, Curve, Input, Step
from .sch import Sch

CALCS: list[Calc] = basic.OUT + analog.OUT + powerel.OUT + embeddedc.OUT + pcb.OUT
BY_ID: dict[str, Calc] = {c.id: c for c in CALCS}


def schematic(calc: Calc, ctx: Ctx) -> Sch:
    s = Sch()
    calc.draw(s, ctx.p, ctx)
    return s
