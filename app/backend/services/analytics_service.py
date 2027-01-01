from datetime import date, datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from ..config.timezone import DEFAULT_RESTAURANT_TIMEZONE

from ..money import format_money
from ..repositories import AnalyticsRepository, OrderRepository
from ..schemas import AnalyticsDayOut, AnalyticsOut, BestSellerOut, ChartBarOut, SettingsOut

CHART_WIDTH = 580
CHART_HEIGHT = 190
PLOT_LEFT = 46
PLOT_RIGHT = 14
PLOT_TOP = 14
PLOT_BOTTOM = 30


def _ts(d: date, tz: ZoneInfo) -> int:
    return int(datetime.combine(d, dtime.min, tzinfo=tz).timestamp())


def _month_bounds(day: date) -> tuple[date, date]:
    start = day.replace(day=1)
    next_start = (start + timedelta(days=32)).replace(day=1)
    return start, next_start


def _parse_day(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def _parse_month(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value + "-01")
    except (ValueError, TypeError):
        return None


class AnalyticsService:
    def __init__(self, session: Session, *, timezone: ZoneInfo | None = None):
        self.session = session
        self.repo = AnalyticsRepository(session)
        self.orders = OrderRepository(session)
        self.timezone = timezone or ZoneInfo(DEFAULT_RESTAURANT_TIMEZONE)

    def _best_sellers(self, orders, limit: int = 5) -> list[BestSellerOut]:
        totals: dict[object, dict] = {}
        for order in orders:
            for line in order.lines:
                key = line.item_id if line.item_id is not None else f"name:{line.name}"
                row = totals.setdefault(key, {"name": line.name, "qty": 0, "revenue": 0})
                row["name"] = line.name
                row["qty"] += line.qty
                row["revenue"] += line.unit_price_cents * line.qty
        total_revenue = sum(r["revenue"] for r in totals.values())
        ranked = sorted(totals.values(), key=lambda data: (-data["qty"], -data["revenue"], data["name"]))
        return [
            BestSellerOut(
                name=data["name"], qty=data["qty"], revenue_cents=data["revenue"],
                share_pct=round(data["revenue"] * 100.0 / total_revenue, 1) if total_revenue else 0.0,
            )
            for data in ranked[:limit]
        ]

    def _build_bars(self, items: list[tuple[str, int, str, bool]], settings: SettingsOut) -> tuple[list[ChartBarOut], str]:
        plot_w = CHART_WIDTH - PLOT_LEFT - PLOT_RIGHT
        plot_h = CHART_HEIGHT - PLOT_TOP - PLOT_BOTTOM
        base_y = CHART_HEIGHT - PLOT_BOTTOM
        max_value = max((value for _, value, _, _ in items), default=0)
        scale_max = max_value if max_value > 0 else 1
        count = max(len(items), 1)
        slot = plot_w / count
        bar_w = min(24.0, slot * 0.62)
        bars: list[ChartBarOut] = []
        for idx, (label, value, tooltip, show_label) in enumerate(items):
            height = (value / scale_max) * plot_h if max_value > 0 else 0.0
            x = PLOT_LEFT + slot * idx + (slot - bar_w) / 2
            y = base_y - height
            bars.append(ChartBarOut(
                label=label, value_label=tooltip, x=round(x, 1), y=round(y, 1),
                width=round(bar_w, 1), height=round(height, 1),
                label_x=round(x + bar_w / 2, 1), show_label=show_label, muted=value == 0,
            ))
        return bars, format_money(max_value, settings.currency_symbol)

    def get_analytics(self, selected_date: str | None, month: str | None, settings: SettingsOut) -> AnalyticsOut:
        today = datetime.now(self.timezone).date()
        try:
            selected = _parse_day(selected_date) or today
            month_override = _parse_month(month)
            if month_override is not None:
                m_start, m_next = _month_bounds(month_override)
                if not (m_start <= selected < m_next):
                    selected = today if m_start <= today < m_next else m_start
            else:
                m_start, m_next = _month_bounds(selected)
            if m_start == date.min:
                raise OverflowError
        except (OverflowError, ValueError):
            selected = today
            m_start, m_next = _month_bounds(today)
        trend_start = selected - timedelta(days=13)
        range_start = min(m_start, trend_start)
        range_end = max(m_next, selected + timedelta(days=1))
        range_ts = _ts(range_start, self.timezone), _ts(range_end, self.timezone)
        with self.session.begin():
            served = self.repo.list_served_between(*range_ts)
            open_orders = self.orders.list_active()
            return self._aggregate(served, open_orders, selected, m_start, m_next, today, settings)

    @staticmethod
    def _totals_by_day(orders, day_of) -> dict[date, tuple[int, int]]:
        totals: dict[date, tuple[int, int]] = {}
        for order in orders:
            d = day_of(order)
            earnings, count = totals.get(d, (0, 0))
            totals[d] = (earnings + order.total_cents, count + 1)
        return totals

    def _aggregate(self, served, open_orders, selected: date, m_start: date, m_next: date,
                   today: date, settings: SettingsOut) -> AnalyticsOut:
        trend_start = selected - timedelta(days=13)

        def served_day(order) -> date:
            return datetime.fromtimestamp(order.updated_at, self.timezone).date()

        month_orders = [o for o in served if m_start <= served_day(o) < m_next]
        day_orders = [o for o in month_orders if served_day(o) == selected]
        day_earnings = sum(o.total_cents for o in day_orders)
        month_earnings = sum(o.total_cents for o in month_orders)
        day_count = len(day_orders)
        open_cents = sum(o.total_cents for o in open_orders)

        # 14-day trend bars
        trend_totals = self._totals_by_day(served, served_day)
        daily_items = []
        for offset in range(14):
            d = trend_start + timedelta(days=offset)
            earnings, count = trend_totals.get(d, (0, 0))
            daily_items.append((
                str(d.day),
                earnings,
                f"{d.isoformat()}: {format_money(earnings, settings.currency_symbol)} · {count} order{'' if count == 1 else 's'}",
                True,
            ))

        # Hourly bars for selected day
        hourly_totals = [0] * 24
        hourly_counts = [0] * 24
        for order in day_orders:
            hour = datetime.fromtimestamp(order.updated_at, self.timezone).hour
            hourly_totals[hour] += order.total_cents
            hourly_counts[hour] += 1
        hourly_items = [
            (
                str(hour),
                hourly_totals[hour],
                f"{hour:02d}:00 · {format_money(hourly_totals[hour], settings.currency_symbol)} · {hourly_counts[hour]} order{'' if hourly_counts[hour] == 1 else 's'}",
                hour % 3 == 0,
            )
            for hour in range(24)
        ]
        daily_bars, daily_max = self._build_bars(daily_items, settings)
        hourly_bars, hourly_max = self._build_bars(hourly_items, settings)

        day_best = self._best_sellers(day_orders)
        month_best = self._best_sellers(month_orders)

        # Calendar month grid (Monday first)
        per_day = self._totals_by_day(month_orders, served_day)
        cells: list[AnalyticsDayOut | None] = [None] * m_start.weekday()
        d = m_start
        while d < m_next:
            earnings, count = per_day.get(d, (0, 0))
            cells.append(AnalyticsDayOut(
                day=d.day, date_iso=d.isoformat(),
                date_label=d.strftime("%A, %d %B %Y"),
                earnings_cents=earnings, orders_count=count,
                is_selected=d == selected, is_today=d == today,
            ))
            d += timedelta(days=1)
        while len(cells) % 7:
            cells.append(None)
        weeks = [cells[i:i + 7] for i in range(0, len(cells), 7)]
        prev_month = (m_start - timedelta(days=1)).strftime("%Y-%m")
        next_month = m_next.strftime("%Y-%m")

        return AnalyticsOut(
            selected_date=selected.isoformat(),
            selected_date_label=selected.strftime("%A, %d %B %Y"),
            month=m_start.strftime("%Y-%m"),
            month_label=m_start.strftime("%B %Y"),
            prev_month=prev_month,
            next_month=next_month,
            today_iso=today.isoformat(),
            day_earnings_cents=day_earnings,
            day_orders_count=day_count,
            day_avg_cents=day_earnings // day_count if day_count else 0,
            month_earnings_cents=month_earnings,
            month_orders_count=len(month_orders),
            open_orders_count=len(open_orders),
            open_orders_cents=open_cents,
            best_seller_day=day_best[0] if day_best else None,
            best_sellers_day=day_best,
            best_sellers_month=month_best,
            daily_bars=daily_bars,
            daily_max_label=daily_max,
            hourly_bars=hourly_bars,
            hourly_max_label=hourly_max,
            calendar_weeks=weeks,
            chart_width=CHART_WIDTH,
            chart_height=CHART_HEIGHT,
            plot_left=PLOT_LEFT,
            axis_y=float(CHART_HEIGHT - PLOT_BOTTOM),
            grid_ys=[
                round((PLOT_TOP + (CHART_HEIGHT - PLOT_BOTTOM)) / 2, 1),
                float(PLOT_TOP),
            ],
            right_x=CHART_WIDTH - PLOT_RIGHT,
            y_label_x=PLOT_LEFT - 6,
            y_max_label_y=float(PLOT_TOP + 3),
            y_zero_label_y=float(CHART_HEIGHT - PLOT_BOTTOM + 3),
            x_label_y=float(CHART_HEIGHT - PLOT_BOTTOM + 14),
        )
