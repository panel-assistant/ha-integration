// The tab bar's collapse to a menu button, ported from the app's switcher.js (panel-assistant/android,
// app/src/main/assets/switcher.js, "Responsive tab bar -> header hamburger"). When the tabs cannot fit
// one line, the bar carries `nav-collapsed` and the menu button replaces them; the button toggles
// `nav-open`, which drops the tabs as a menu below the bar. The app sets these classes on body, this on
// the bar itself; the shared component rules in tokens.mjs match either.
//
// bar: the .topbar; nav: its .nav; burger: its .navburger; doc: where an outside click or Escape closes the menu.
export function tabBar({ bar, nav, burger, doc }) {
  const has = name => bar.classList.contains(name);
  function setOpen(open) {
    bar.classList.toggle('nav-open', !!open);
    burger.setAttribute('aria-expanded', open ? 'true' : 'false');
  }
  // Measured with the tabs forced onto one line, exactly as the app does. A hidden bar has no width to
  // measure, so it keeps its state until it is shown and fitted again. Returns whether it measured.
  function fit() {
    if (!bar.getClientRects().length) return false;
    bar.classList.remove('nav-collapsed');
    nav.classList.add('nav-measure');
    const overflow = nav.scrollWidth > nav.clientWidth + 1;
    nav.classList.remove('nav-measure');
    bar.classList.toggle('nav-collapsed', overflow);
    if (!overflow) setOpen(false);
    return true;
  }
  burger.setAttribute('aria-expanded', 'false');
  burger.setAttribute('aria-controls', nav.getAttribute('id'));
  burger.addEventListener('click', event => {
    event.stopPropagation();
    setOpen(!has('nav-open'));
  });
  doc.addEventListener('click', () => { if (has('nav-open')) setOpen(false); });
  doc.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !has('nav-open')) return;
    setOpen(false);
    burger.focus();
  });
  return { fit, setOpen };
}
