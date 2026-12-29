from .analytics_day_out import AnalyticsDayOut
from .best_seller_out import BestSellerOut
from .chart_bar_out import ChartBarOut
from .out_model import OutModel


class AnalyticsOut(OutModel):
    selected_date: str
    selected_date_label: str
    month: str
    month_label: str
    prev_month: str
    next_month: str
    today_iso: str
    day_earnings_cents: int
    day_orders_count: int
    day_avg_cents: int
    month_earnings_cents: int
    month_orders_count: int
    open_orders_count: int
    open_orders_cents: int
    best_seller_day: BestSellerOut | None
    best_sellers_day: list[BestSellerOut]
    best_sellers_month: list[BestSellerOut]
    daily_bars: list[ChartBarOut]
    daily_max_label: str
    hourly_bars: list[ChartBarOut]
    hourly_max_label: str
    calendar_weeks: list[list[AnalyticsDayOut | None]]
    chart_width: int
    chart_height: int
    plot_left: int
    axis_y: float
    grid_ys: list[float]
    right_x: int
    y_label_x: int
    y_max_label_y: float
    y_zero_label_y: float
    x_label_y: float
