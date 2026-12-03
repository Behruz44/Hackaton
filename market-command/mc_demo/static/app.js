
(function () {
  var root = document.documentElement, body = document.body;
  root.classList.add('js');
  var top = document.querySelector('.top');
  function onScroll() { if (top) { top.classList.toggle('scrolled', window.scrollY > 8); } }
  window.addEventListener('scroll', onScroll, {passive: true});
  onScroll();
  var calm = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var io = (!calm && 'IntersectionObserver' in window) ? new IntersectionObserver(function (entries) {
    for (var i = 0; i < entries.length; i++) {
      if (entries[i].isIntersecting) { entries[i].target.classList.add('in'); io.unobserve(entries[i].target); }
    }
  }, {rootMargin: '0px 0px -6% 0px', threshold: 0.06}) : null;
  function reveal(scope) {   // blocks below the first screen rise on scroll; visible ones show at once
    var els = scope.querySelectorAll('.rv');
    var edge = window.innerHeight;
    for (var i = 0; i < els.length; i++) {
      var el = els[i];
      if (el.parentElement && el.parentElement.closest('.rv')) { continue; }
      if (!io) { el.classList.add('in'); continue; }
      if (el.getBoundingClientRect().top > edge) { el.classList.add('rv'); io.observe(el); }
      else if (el.classList.contains('rv')) { el.classList.add('in'); }
    }
  }
  var view = document.getElementById('view'), origin = document.getElementById('origin');
  view.classList.add('enter');   // screen entry runs once; a pair change uses 'swap'
  setTimeout(function () { view.classList.remove('enter'); }, 1600);
  var originBody = document.getElementById('origin-body');
  var state = JSON.parse(document.getElementById('state').textContent);
  function query(extra) {
    var parts = [], all = {lang: state.lang};
    var k;
    for (k in state.params) { all[k] = state.params[k]; }
    for (k in (extra || {})) { all[k] = extra[k]; }
    for (k in all) { parts.push(encodeURIComponent(k) + '=' + encodeURIComponent(all[k])); }
    return parts.join('&');
  }
  function sync() {
    var theme = root.getAttribute('data-theme') || 'auto';
    var links = document.querySelectorAll('a[data-screen], a[data-lang]');
    for (var i = 0; i < links.length; i++) {
      var a = links[i], extra = {theme: theme};
      extra.screen = a.getAttribute('data-screen') || state.screen;
      if (a.hasAttribute('data-lang')) { extra.lang = a.getAttribute('data-lang'); }
      if (a.hasAttribute('data-fn')) { extra['w.fn'] = a.getAttribute('data-fn'); }
      if (a.hasAttribute('data-pair')) { extra['w.pair'] = a.getAttribute('data-pair'); }
      a.setAttribute('href', '/?' + query(extra));
    }
    try { history.replaceState(null, '', '/?' + query({screen: state.screen, theme: theme})); } catch (e) {}
  }
  function fill() {   // number fields: the script fills values from the address, the markup has none
    var ins = view.querySelectorAll('input[data-param]');
    for (var i = 0; i < ins.length; i++) {
      var v = state.params[ins[i].getAttribute('data-param')];
      ins[i].value = v === undefined ? '' : v;
    }
  }
  function closeOrigin() {
    originBody.innerHTML = '';
    origin.classList.add('empty');
    origin.parentNode.classList.remove('open');
    var on = document.querySelectorAll('.num.on');
    for (var i = 0; i < on.length; i++) { on[i].classList.remove('on'); }
  }
  function load() {
    view.setAttribute('aria-busy', 'true');
    body.classList.add('loading');
    fetch('/view/' + state.screen + '?' + query()).then(function (r) { return r.text(); }).then(function (text) {
      view.classList.remove('enter');
      view.classList.add('swap');
      view.innerHTML = text;
      fill();
      view.removeAttribute('aria-busy');
      body.classList.remove('loading');
      closeOrigin();
      sync();
      reveal(view);
    }).catch(function () {
      view.removeAttribute('aria-busy');
      body.classList.remove('loading');
      view.textContent = state.failed;
    });
  }
  function openOrigin(el) {
    var on = document.querySelectorAll('.num.on');
    for (var j = 0; j < on.length; j++) { on[j].classList.remove('on'); }
    if (view.contains(el)) { el.classList.add('on'); }
    origin.classList.remove('empty');
    origin.parentNode.classList.add('open');
  }
  function showOrigin(el) {
    var lazy = el.getAttribute('data-lazy');
    if (lazy) {
      var id = (el.getAttribute('data-src') || '').split(';')[0].split(':')[0];
      originBody.textContent = state.loading;
      openOrigin(el);
      fetch('/origin?set=' + encodeURIComponent(lazy) + '&id=' + encodeURIComponent(id) + '&lang=' +
        encodeURIComponent(state.lang)).then(function (r) { return r.text(); }).then(function (text) {
        originBody.innerHTML = text;
      }).catch(function () { originBody.textContent = state.failed; });
      return;
    }
    var keys = (el.getAttribute('data-o') || '').split(';'), parts = [];
    for (var i = 0; i < keys.length; i++) {
      var block = keys[i] ? document.getElementById(keys[i]) : null;
      if (block) { parts.push('<div class="origin">' + block.innerHTML + '</div>'); }
    }
    if (!parts.length) { return; }
    originBody.innerHTML = parts.join('');
    openOrigin(el);
  }
  document.addEventListener('click', function (e) {
    var el = e.target.closest ? e.target.closest('.num') : null;
    if (el) { showOrigin(el); return; }
    var commit = e.target.closest ? e.target.closest('[data-commit]') : null;
    if (commit) {   // 'Check' sends the field text the same way as Enter
      var tin = document.querySelector('input[data-text]');
      if (tin && tin.value.trim() !== (state.params[tin.getAttribute('data-param')] || '')) {   // already sent on leaving the field: do not repeat
        tin.dispatchEvent(new Event('change', {bubbles: true}));
      }
      return;
    }
    var pick = e.target.closest('[data-param][data-v]');
    if (pick && pick.tagName !== 'OPTION') {
      var param = pick.getAttribute('data-param');
      if (param === 'case') { state.params = state.params.product ? {product: state.params.product} : {}; }
      if (pick.hasAttribute('data-drop')) {
        var drops = pick.getAttribute('data-drop').split(' ');
        for (var d = 0; d < drops.length; d++) { delete state.params[drops[d]]; }
      }
      state.params[param] = pick.getAttribute('data-v');
      load();
      return;
    }
    var reset = e.target.closest('[data-reset]');
    if (reset) {
      var keep = {};
      if (state.params.product) { keep.product = state.params.product; }
      if (state.params['case']) { keep['case'] = state.params['case']; }
      if (reset.getAttribute('data-reset') === 'wb' && state.params['w.fn']) { keep['w.fn'] = state.params['w.fn']; }
      state.params = keep;
      load();
      return;
    }
    if (e.target.closest('#origin .close')) { closeOrigin(); return; }
    var toggle = e.target.closest('#ids');
    if (toggle) {
      var shown = body.classList.toggle('ids');
      toggle.setAttribute('aria-pressed', shown ? 'true' : 'false');
      return;
    }
  });
  document.addEventListener('keydown', function (e) {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.classList && e.target.classList.contains('num') &&
        e.target.tagName !== 'BUTTON') {
      e.preventDefault();
      showOrigin(e.target);
    }
    if (e.key === 'Escape') { closeOrigin(); }
  });
  document.addEventListener('change', function (e) {
    var sel = e.target;
    if (sel.tagName === 'INPUT' && sel.hasAttribute('data-param') && sel.hasAttribute('data-text')) {   // claim text: the server parses and checks it
      var tkey = sel.getAttribute('data-param'), tval = sel.value.trim();
      if (tval === '') { delete state.params[tkey]; } else { state.params[tkey] = tval; }
      var cp = tkey.slice(0, tkey.length - 4);   // new text resets earlier field edits (language and link values stay)
      for (var pk in state.params) {
        if (pk.indexOf(cp) === 0 && pk !== tkey && pk !== cp + 'tl' && pk.indexOf(cp + 'lk.') !== 0) { delete state.params[pk]; }
      }
      load();
      return;
    }
    if (sel.tagName === 'INPUT' && sel.hasAttribute('data-param')) {   // form number: the server checks it
      var key = sel.getAttribute('data-param'), text = sel.value.trim().replace(',', '.');
      if (text !== '' && !/^-?[0-9]{1,13}([.][0-9]{1,9})?$/.test(text)) {   // same format as the server
        sel.classList.add('bad');
        sel.setAttribute('aria-invalid', 'true');
        return;
      }
      if (text === '') { delete state.params[key]; } else { state.params[key] = text; }
      load();
      return;
    }
    if (sel.tagName === 'SELECT' && sel.hasAttribute('data-param')) {
      var name = sel.getAttribute('data-param');
      var value = sel.options[sel.selectedIndex].getAttribute('data-v');
      if (name === 'case') { state.params = state.params.product ? {product: state.params.product} : {}; }
      if (value === '') { delete state.params[name]; } else { state.params[name] = value; }
      load();
    }
  });
  var cur = document.querySelectorAll('.menu [aria-current=page]');
  for (var c = 0; c < cur.length; c++) {
    if (cur[c].parentNode.scrollWidth > cur[c].parentNode.clientWidth) {
      cur[c].scrollIntoView({block: 'nearest', inline: 'center'});   // narrow screen: keep the current section visible
    }
  }
  fill();
  sync();
  reveal(view);
})();
