from pathlib import Path
import unittest

import tests.helpers as helpers

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "app" / "web"
TEMPLATES = WEB / "templates"
STATIC = WEB / "static"


def admin_js():
    return "\n".join(
        (STATIC / name).read_text()
        for name in ("admin_shell.js", "admin_notifications.js", "admin_order_edit.js")
    )


class UiCohesionTests(unittest.TestCase):
    def test_flash_and_contrast_tokens(self):
        css = helpers.read_static_css()
        self.assertIn("--ink-faint: #74685c;", css)
        self.assertIn(".flash {\n  display: block;", css)
        design = (ROOT / "docs" / "design" / "DESIGN.md").read_text()
        self.assertIn("`--ink-faint: #74685c`", design)

    def test_unified_touch_and_print_rules(self):
        css = helpers.read_static_css()
        self.assertIn("@media (max-width: 980px), (pointer: coarse)", css)
        print_rules = css.split("@media print {", 1)[1]
        for selector in (
            ".skip-link",
            ".ticket-actions",
            ".table-tile-actions",
            ".table-actions",
            ".recent-actions",
        ):
            self.assertIn(selector, print_rules)

    def test_calendar_phone_scroll_and_order_line_wrap(self):
        analytics = (TEMPLATES / "admin_analytics.html").read_text()
        self.assertIn('class="cal-scroll"', analytics)
        self.assertIn("grid-template-columns: auto minmax(0, 1fr);", helpers.read_static_css())

    def test_customer_shell_skip_link_and_empty_menu(self):
        base = (TEMPLATES / "base.html").read_text()
        self.assertIn('href="#customer-main"', base)
        self.assertIn('id="customer-main"', base)
        menu = (TEMPLATES / "menu.html").read_text()
        self.assertIn("The menu isn't available right now", menu)
        self.assertIn('title="{{ item.description }}"', menu)

    def test_tables_rows_keep_status_column_aligned(self):
        css = helpers.read_static_css()
        template = (TEMPLATES / "admin_tables.html").read_text()
        self.assertIn(
            "grid-template-columns: minmax(0, 1.2fr) minmax(0, 1.4fr) minmax(220px, 1fr);",
            css,
        )
        self.assertIn(".table-status { text-align: center; }", css)
        self.assertIn(".table-status { text-align: left; }", css)
        self.assertIn('class="table-status"', template)

    def test_disabled_admin_controls_stay_styled(self):
        css = helpers.read_static_css()
        self.assertIn('.icon-btn:disabled, .icon-btn[aria-disabled="true"]', css)
        self.assertIn(".icon-btn:disabled:hover {", css)
        self.assertIn(".icon-btn-danger:disabled:hover {", css)
        self.assertIn(".status-switch.is-disabled:hover {", css)

    def test_mobile_drawer_close_and_veg_nav_sync(self):
        base = (TEMPLATES / "admin_base.html").read_text()
        self.assertIn('id="sidebar-close"', base)
        admin_js = (STATIC / "admin_shell.js").read_text()
        self.assertIn('getElementById("sidebar-close")', admin_js)
        menu_js = (STATIC / "menu.js").read_text()
        self.assertIn("link.hidden = block.hidden", menu_js)

    def test_menu_management_uses_dialogs_without_inline_forms(self):
        template = (TEMPLATES / "admin_menu.html").read_text()
        css = helpers.read_static_css()
        js = (STATIC / "admin_menu.js").read_text()
        self.assertIn('id="add-category-dialog"', template)
        self.assertIn('id="add-item-dialog"', template)
        self.assertIn("edit-category-{{ category.id }}", template)
        self.assertIn("edit-item-{{ item.id }}", template)
        self.assertNotIn("edit-drawer", template)
        self.assertNotIn("cat-edit", template)
        self.assertNotIn("admin-create-grid", template)
        self.assertIn('src="/static/admin_menu.js"', template)
        self.assertIn("data-photo-clear", template)
        self.assertIn("menu-option-box", template)
        self.assertIn(".menu-option input:checked + .menu-option-box", css)
        self.assertIn(".menu-dialog:not([open])", css)
        self.assertIn(".menu-dialog", css)
        self.assertIn("showModal", js)
        self.assertIn("FileReader", js)
        self.assertIn("confirmAction", js)
        self.assertIn("#admin-main", js)
        self.assertIn("#admin-main > .flash.err", js)
        self.assertIn("novalidate", template)

    def test_foundation_tokens_focus_forced_colors_and_safe_area(self):
        css = helpers.read_static_css()
        for snippet in (
            "--control-line: #8a7a69;",
            "--control-h-sm: 34px;",
            "--z-notif: 55;",
            '[role="button"]):focus-visible',
            "@media (forced-colors: active)",
            ".confirm-dialog.is-fallback[open]",
            "scroll-padding-top: 72px;",
            "env(safe-area-inset-bottom)",
            ".orders-stale",
            ".chart-scroll",
        ):
            self.assertIn(snippet, css)
        for name in ("base.html", "admin_base.html"):
            template = (TEMPLATES / name).read_text()
            self.assertIn("viewport-fit=cover", template)

    def test_customer_menu_semantics_and_disabled_orders_button(self):
        menu = (TEMPLATES / "menu.html").read_text()
        js = (STATIC / "menu.js").read_text()
        css = helpers.read_static_css()
        self.assertIn('data-orders-disabled="true"', menu)
        self.assertNotIn('<span class="orders-link is-disabled" role="button"', menu)
        self.assertNotIn('role="Timer"', (TEMPLATES / "orders.html").read_text())
        self.assertIn('class="stepper" role="group"', menu)
        self.assertIn("<output", menu)
        self.assertIn('id="cart-status" role="status"', menu)
        self.assertIn("link.dataset.ordersDisabled", js)
        self.assertIn("prefers-reduced-motion", js)
        self.assertIn(".cart-empty", css)
        self.assertIn(".dish-grid.compact", css)

    def test_admin_shell_interaction_accessibility(self):
        base = (TEMPLATES / "admin_base.html").read_text()
        js = admin_js()
        confirm = (STATIC / "confirm.js").read_text()
        self.assertIn('aria-current="page"', base)
        self.assertIn('aria-controls="notif-panel"', base)
        self.assertIn("sidebar.inert = mobile && !open", js)
        self.assertIn("setOrdersStale", js)
        self.assertIn("data-order-edit-form", js)
        self.assertIn("is-fallback", confirm)
        self.assertIn("submitter.name", confirm)
        self.assertIn("globalThis.submitFormWith = submitWith", confirm)
        self.assertNotIn("window.confirm", confirm)
        self.assertIn("globalThis.submitFormWith(form, submitter)", js)
        self.assertIn("delete form.dataset.orderConfirmApproved", js)
        self.assertIn("closeUserDialog", js)
        self.assertIn('location.href = adminBase + "/orders?focus="', js)

    def test_admin_scripts_split_and_loaded_in_order(self):
        base = (TEMPLATES / "admin_base.html").read_text()
        self.assertFalse((STATIC / "admin.js").exists())
        scripts = (
            "/static/admin_shell.js",
            "/static/admin_notifications.js",
            "/static/admin_order_edit.js",
            "/static/confirm.js",
        )
        positions = [base.index(src) for src in scripts]
        self.assertEqual(positions, sorted(positions))

    def test_forgot_countdown_keeps_live_region_quiet(self):
        template = (TEMPLATES / "forgot_password.html").read_text()
        js = (STATIC / "forgot.js").read_text()
        self.assertIn('id="forgot-cooldown"', template)
        self.assertIn('aria-hidden="true"', template)
        self.assertIn('id="forgot-cooldown-live" role="status"', template)
        self.assertIn("live.textContent", js)

    def test_charts_calendar_and_roles_accessibility(self):
        analytics = (TEMPLATES / "admin_analytics.html").read_text()
        roles = (TEMPLATES / "admin_roles.html").read_text()
        roles_js = (STATIC / "roles.js").read_text()
        menu_js = (STATIC / "admin_menu.js").read_text()
        self.assertIn('class="chart-scroll"', analytics)
        self.assertIn('<details class="chart-data">', analytics)
        self.assertIn('aria-label="{{ cell.date_label }}', analytics)
        self.assertIn('aria-current="date"', analytics)
        self.assertIn('id="role-dialog-error"', roles)
        self.assertIn("Select at least one permission", roles_js)
        self.assertIn('builder.removeAttribute("aria-invalid")', roles_js)
        self.assertIn("showFieldError", menu_js)
        self.assertIn('for="new-item-image"', (TEMPLATES / "admin_menu.html").read_text())

    def test_css_split_and_load_order_preserved(self):
        base = (TEMPLATES / "base.html").read_text()
        admin_base = (TEMPLATES / "admin_base.html").read_text()
        for template, names in (
            (base, ("tokens.css", "style.css", "customer.css", "responsive.css")),
            (admin_base, ("tokens.css", "style.css", "admin.css", "responsive.css")),
        ):
            positions = [template.index("/static/" + name) for name in names]
            self.assertEqual(positions, sorted(positions))
            self.assertEqual(template.count('rel="stylesheet"'), 4)
        tokens = (STATIC / "tokens.css").read_text()
        shared = (STATIC / "style.css").read_text()
        admin = (STATIC / "admin.css").read_text()
        customer = (STATIC / "customer.css").read_text()
        responsive = (STATIC / "responsive.css").read_text()
        self.assertIn(":root {", tokens)
        self.assertIn(".brand-mark {", shared)
        self.assertIn(".line-controls {", shared)
        self.assertIn(".btn {", shared)
        self.assertIn(".admin-shell {", admin)
        self.assertNotIn(":root {", admin)
        self.assertIn(".guest-card {", customer)
        self.assertIn("@media print {", responsive)
        for css in (tokens, shared, admin, customer):
            self.assertNotIn("@media print {", css)


if __name__ == "__main__":
    unittest.main()
