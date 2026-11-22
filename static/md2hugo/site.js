(function () {
  'use strict';

  var body = document.body;
  var mq = window.matchMedia('(max-width: 900px)');
  var sidebarToggle = document.getElementById('sidebar-toggle');
  var sidebarClose = document.getElementById('sidebar-close');
  var backdrop = document.getElementById('sidebar-backdrop');
  var STORAGE_KEY = 'md2hugo-sidebar-collapsed';

  function isMobile() {
    return mq.matches;
  }

  function syncToggle() {
    if (!sidebarToggle) return;
    var expanded = isMobile()
      ? body.classList.contains('sidebar-open')
      : !body.classList.contains('sidebar-collapsed');
    sidebarToggle.setAttribute('aria-expanded', String(expanded));
  }

  function saveCollapsed(value) {
    try {
      localStorage.setItem(STORAGE_KEY, value ? '1' : '0');
    } catch (error) {
      /* ignore */
    }
  }

  function toggleSidebar() {
    if (isMobile()) {
      body.classList.toggle('sidebar-open');
    } else {
      saveCollapsed(body.classList.toggle('sidebar-collapsed'));
    }
    syncToggle();
  }

  function closeMobileSidebar() {
    body.classList.remove('sidebar-open');
    syncToggle();
  }

  if (sidebarToggle) {
    sidebarToggle.addEventListener('click', toggleSidebar);
  }
  if (sidebarClose) {
    sidebarClose.addEventListener('click', function () {
      if (isMobile()) {
        closeMobileSidebar();
      } else {
        body.classList.add('sidebar-collapsed');
        saveCollapsed(true);
        syncToggle();
      }
    });
  }
  if (backdrop) {
    backdrop.addEventListener('click', closeMobileSidebar);
  }
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') closeMobileSidebar();
  });

  if (!isMobile()) {
    try {
      if (localStorage.getItem(STORAGE_KEY) === '1') {
        body.classList.add('sidebar-collapsed');
      }
    } catch (error) {
      /* ignore */
    }
  }
  syncToggle();

  document.querySelectorAll('.nav-toggle').forEach(function (button) {
    button.addEventListener('click', function () {
      var expanded = button.getAttribute('aria-expanded') === 'true';
      var target = document.getElementById(button.getAttribute('aria-controls'));
      button.setAttribute('aria-expanded', String(!expanded));
      if (target) target.hidden = expanded;
    });
  });

  document.querySelectorAll('.content table').forEach(function (table) {
    var wrapper = document.createElement('div');
    wrapper.className = 'table-wrap';
    table.parentNode.insertBefore(wrapper, table);
    wrapper.appendChild(table);
  });

  function onViewportChange() {
    if (!isMobile()) {
      body.classList.remove('sidebar-open');
    } else {
      body.classList.remove('sidebar-collapsed');
    }
    syncToggle();
  }

  if (mq.addEventListener) {
    mq.addEventListener('change', onViewportChange);
  } else if (mq.addListener) {
    mq.addListener(onViewportChange);
  }
})();
