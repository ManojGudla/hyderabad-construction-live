"""The map's right-click menu: "Copy coordinates". (Its behaviour in a browser, in frames that refuse the clipboard
interface, was checked with a headless Chromium; these tests pin what the page must contain for that to work.)"""

import folium

from hcl import mapmenu


def _map_html() -> tuple[folium.Map, str]:
    m = folium.Map(location=[17.385, 78.4867], zoom_start=11)
    mapmenu.add_copy_menu(m)
    return m, m.get_root().render()


def test_the_map_gets_the_copy_coordinates_menu():
    m, html = _map_html()
    assert html.count("map.on('contextmenu'") == 1  # right-click, and a long press on a phone
    assert "Copy coordinates" in html
    assert f"var map = {m.get_name()};" in html
    assert "var DIGITS = 5;" in html  # about 1 m, as everywhere else in the app
    head = html.split("</head>")[0]
    assert ".hcl-ctx-copy" in head and ".hcl-ctx-coords" in head  # its look sits in the page head


def test_the_copy_works_where_the_clipboard_interface_is_refused():
    """The map runs in frames that may not allow navigator.clipboard, so the copy command on the selected numbers
    comes first, puts plain text on the clipboard, and the numbers get selected when everything is refused."""
    _m, html = _map_html()
    assert html.index("document.execCommand('copy')") < html.index("navigator.clipboard.writeText")
    assert "setData('text/plain', text)" in html
    assert "Press Ctrl+C to copy" in html and "Select the numbers to copy" in html


def test_a_click_elsewhere_only_closes_the_menu():
    """A left click that closes the menu must not reach the map (which would open that spot and start a lookup)."""
    _m, html = _map_html()
    tail = html[html.index("container.addEventListener('click'"):]
    assert "ev.stopPropagation();" in tail and "}, true);" in tail  # caught on the way down, before Leaflet


def test_a_second_call_does_not_add_a_second_menu():
    _m, html = _map_html()
    assert "if (!map || map._hclCopyMenu) { return; }" in html
