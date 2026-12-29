from .out_model import OutModel


class ChartBarOut(OutModel):
    label: str
    value_label: str
    x: float
    y: float
    width: float
    height: float
    label_x: float
    show_label: bool = True
    muted: bool = False
