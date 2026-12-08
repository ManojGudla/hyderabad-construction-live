"""The map's right-click menu: "Copy coordinates".

Right-click any spot on the map (press and hold it on a phone) and a small menu opens on that spot. "Copy coordinates"
puts its latitude and longitude on the clipboard as "17.44731, 78.37672", the form this app's search box, Google Maps
and most map tools read. The numbers also show in the menu, so they can be read or selected by hand.

While the menu is open, a click anywhere else on the map only closes it, so closing the menu never starts a lookup.

The map runs inside frames (Streamlit's component frame, the Streamlit Cloud page and the hyderabad.manowj.com page
around it). A browser lets a framed page use the newer clipboard interface only when every frame around it allows
it, so the menu first selects the numbers it shows and runs the page's own copy command, which needs nothing but the
person's click, and puts plain text on the clipboard. It tries the newer interface after that. If both are refused,
it leaves the numbers selected and says which keys copy them."""

from __future__ import annotations

from branca.element import Element, MacroElement
from jinja2 import Template

DIGITS = 5  # 5 decimal places is about 1 metre, the precision the app uses for a spot everywhere else

INK, SLATE, GREEN = "#1F2428", "#5B646B", "#1E5E45"

MENU_CSS = f"""<style>
.hcl-ctx .leaflet-popup-content-wrapper{{padding:4px;border-radius:10px;
  box-shadow:0 8px 24px rgba(31,36,40,.18),0 0 0 1px rgba(31,36,40,.10);}}
.hcl-ctx .leaflet-popup-tip{{box-shadow:0 2px 6px rgba(31,36,40,.16);}}
.hcl-ctx .leaflet-popup-content{{margin:0;line-height:1.3;}}
.hcl-ctx-copy{{display:flex;align-items:center;gap:8px;width:100%;margin:0;padding:8px 12px 8px 10px;border:0;
  border-radius:7px;background:transparent;color:{INK};font:600 14px/1.25 system-ui,-apple-system,"Segoe UI",Roboto,
  Arial,sans-serif;text-align:left;white-space:nowrap;cursor:pointer;}}
.hcl-ctx-copy:hover{{background:#EEF1EF;}}
.hcl-ctx-copy:focus{{outline:none;}}
.hcl-ctx-copy:focus-visible{{outline:2px solid {GREEN};outline-offset:-2px;}}
.hcl-ctx-copy .hcl-ctx-icon{{display:inline-flex;flex:none;width:16px;height:16px;}}
.hcl-ctx-copy svg{{width:16px;height:16px;}}
.hcl-ctx-copy.done{{color:{GREEN};}}
.hcl-ctx-coords{{margin:0;padding:0 12px 7px 34px;color:{SLATE};white-space:nowrap;cursor:text;
  font:12.5px/1.3 "IBM Plex Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  -webkit-user-select:all;user-select:all;}}
@media (pointer:coarse){{
  .hcl-ctx-copy{{padding:13px 14px 12px 12px;font-size:15px;}}  /* a finger-sized target on phones */
  .hcl-ctx-coords{{padding:0 14px 10px 36px;font-size:13px;}}
}}
</style>"""


class CopyCoordsMenu(MacroElement):
    """Script that runs with the map: right-click (or press and hold) opens the "Copy coordinates" menu."""

    _template = Template("""
        {% macro script(this, kwargs) %}
        (function() {
          var map = {{ this._parent.get_name() }};
          if (!map || map._hclCopyMenu) { return; }
          map._hclCopyMenu = true;
          var DIGITS = {{ this.digits }};
          var COPY_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
            + 'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="11" '
            + 'height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/></svg>';
          var DONE_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" '
            + 'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
          var container = map.getContainer();
          var popup = L.popup({closeButton: false, className: 'hcl-ctx', minWidth: 0, maxWidth: 300,
                               autoPanPadding: [12, 12], offset: [0, 2]});
          var turn = 0;

          function copyBySelection(text, node) {
            var sel = window.getSelection();
            var range = document.createRange();
            range.selectNodeContents(node);
            sel.removeAllRanges();
            sel.addRange(range);
            var put = function(ev) {
              if (ev.clipboardData) { ev.clipboardData.setData('text/plain', text); ev.preventDefault(); }
            };
            document.addEventListener('copy', put, true);
            var ok = false;
            try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
            document.removeEventListener('copy', put, true);
            sel.removeAllRanges();
            return ok;
          }

          function copy(text, node, done) {
            if (copyBySelection(text, node)) { done(true); return; }
            if (navigator.clipboard && navigator.clipboard.writeText) {
              navigator.clipboard.writeText(text).then(function() { done(true); }, function() { done(false); });
              return;
            }
            done(false);
          }

          function close() {
            var el = popup.getElement();
            var hadFocus = !!(el && el.contains(document.activeElement));
            map.closePopup(popup);
            if (hadFocus) { container.focus({preventScroll: true}); }
          }

          map.on('contextmenu', function(e) {
            var mine = ++turn;
            var oe = e.originalEvent || {};
            var byPointer = oe.button === 2 || !!oe._simulated || !!oe.pointerType;  // not the keyboard's menu key
            var text = e.latlng.lat.toFixed(DIGITS) + ', ' + e.latlng.lng.toFixed(DIGITS);
            var menu = L.DomUtil.create('div', 'hcl-ctx-menu');
            var btn = L.DomUtil.create('button', 'hcl-ctx-copy', menu);
            btn.type = 'button';
            var icon = L.DomUtil.create('span', 'hcl-ctx-icon', btn);
            icon.innerHTML = COPY_ICON;
            var label = L.DomUtil.create('span', 'hcl-ctx-label', btn);
            label.setAttribute('aria-live', 'polite');
            label.textContent = 'Copy coordinates';
            var coords = L.DomUtil.create('p', 'hcl-ctx-coords', menu);
            coords.textContent = text;
            coords.title = 'Latitude, longitude';

            btn.addEventListener('click', function() {
              copy(text, coords, function(ok) {
                if (mine !== turn || !map.hasLayer(popup)) { return; }
                if (ok) {
                  btn.classList.add('done');
                  icon.innerHTML = DONE_ICON;
                  label.textContent = 'Copied';
                  setTimeout(function() { if (mine === turn && map.hasLayer(popup)) { close(); } }, 1100);
                  return;
                }
                var mac = /Mac|iPhone|iPad|iPod/.test(navigator.platform || navigator.userAgent || '');
                label.textContent = L.Browser.mobile ? 'Select the numbers to copy'
                  : (mac ? 'Press \\u2318C to copy' : 'Press Ctrl+C to copy');
                var focused = document.activeElement === btn;
                popup.update();  // the longer words need a wider menu; this puts the menu back in the page
                if (focused) { btn.focus({preventScroll: true}); }
                var range = document.createRange();
                range.selectNodeContents(coords);
                var sel = window.getSelection();
                sel.removeAllRanges();
                sel.addRange(range);
              });
            });
            menu.addEventListener('keydown', function(ev) {
              if (ev.key === 'Escape' || ev.key === 'Esc') { ev.preventDefault(); ev.stopPropagation(); close(); }
            });

            popup.setLatLng(e.latlng).setContent(menu).openOn(map);
            if (!byPointer) { btn.focus({preventScroll: true}); }  // opened from the keyboard: Enter copies
          });

          // A click elsewhere while the menu is open only closes the menu: it does not pick that spot.
          container.addEventListener('click', function(ev) {
            if (!map.hasLayer(popup)) { return; }
            var el = popup.getElement();
            if (el && el.contains(ev.target)) { return; }
            if (map.dragging && map.dragging.moved()) { return; }
            ev.stopPropagation();
            ev.preventDefault();
            close();
          }, true);
        })();
        {% endmacro %}
    """)

    def __init__(self, digits: int = DIGITS):
        super().__init__()
        self._name = "CopyCoordsMenu"
        self.digits = int(digits)


def add_copy_menu(m) -> None:
    """Gives a folium map the right-click "Copy coordinates" menu."""
    m.get_root().header.add_child(Element(MENU_CSS))
    CopyCoordsMenu().add_to(m)
