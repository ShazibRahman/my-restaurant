from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "app" / "web"
TEMPLATES = WEB / "templates"
STATIC = WEB / "static"


class UiCohesionTests(unittest.TestCase):
    def test_flash_and_contrast_tokens(self):
        css = (STATIC / "style.css").read_text()
        self.assertIn("--ink-faint: #74685c;", css)
        self.assertIn(".flash {\n  display: block;", css)
        design = (ROOT / "docs" / "design" / "DESIGN.md").read_text()
        self.assertIn("`--ink-faint: #74685c`", design)

    def test_unified_touch_and_print_rules(self):
        css = (STATIC / "style.css").read_text()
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
        self.assertIn("grid-template-columns: auto minmax(0, 1fr);", (STATIC / "style.css").read_text())

    def test_customer_shell_skip_link_and_empty_menu(self):
        base = (TEMPLATES / "base.html").read_text()
        self.assertIn('href="#customer-main"', base)
        self.assertIn('id="customer-main"', base)
        menu = (TEMPLATES / "menu.html").read_text()
        self.assertIn("The menu isn't available right now", menu)
        self.assertIn('title="{{ item.description }}"', menu)

    def test_tables_rows_keep_status_column_aligned(self):
        css = (STATIC / "style.css").read_text()
        template = (TEMPLATES / "admin_tables.html").read_text()
        self.assertIn(
            "grid-template-columns: minmax(0, 1.2fr) minmax(0, 1.4fr) minmax(220px, 1fr);",
            css,
        )
        self.assertIn(".table-status { text-align: center; }", css)
        self.assertIn(".table-status { text-align: left; }", css)
        self.assertIn('class="table-status"', template)

    def test_disabled_admin_controls_stay_styled(self):
        css = (STATIC / "style.css").read_text()
        self.assertIn('.icon-btn:disabled, .icon-btn[aria-disabled="true"]', css)
        self.assertIn(".icon-btn:disabled:hover {", css)
        self.assertIn(".icon-btn-danger:disabled:hover {", css)
        self.assertIn(".status-switch.is-disabled:hover {", css)

    def test_mobile_drawer_close_and_veg_nav_sync(self):
        base = (TEMPLATES / "admin_base.html").read_text()
        self.assertIn('id="sidebar-close"', base)
        admin_js = (STATIC / "admin.js").read_text()
        self.assertIn('getElementById("sidebar-close")', admin_js)
        menu_js = (STATIC / "menu.js").read_text()
        self.assertIn("link.hidden = block.hidden", menu_js)

    def test_menu_management_uses_dialogs_without_inline_forms(self):
        template = (TEMPLATES / "admin_menu.html").read_text()
        css = (STATIC / "style.css").read_text()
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


if __name__ == "__main__":
    unittest.main()
