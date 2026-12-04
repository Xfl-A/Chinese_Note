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

  function decodeHash(value) {
    try {
      return decodeURIComponent(value);
    } catch (error) {
      return value;
    }
  }

  // 每个标题的折叠范围：从该标题之后，到下一个同级或更高级标题之前。
  function initHeadingCollapse(content) {
    var headings = Array.prototype.filter.call(
      content.querySelectorAll('h1, h2, h3, h4, h5, h6'),
      function (heading) {
        return (
          !heading.classList.contains('subdocs-title') &&
          !heading.closest('.subdocs') &&
          !heading.closest('summary')
        );
      }
    );
    if (!headings.length) return;

    var states = new Map();
    var sections = new Map();
    var labels = new Map();

    function headingLevel(heading) {
      return Number(heading.tagName.charAt(1));
    }

    function sectionNodes(heading) {
      var cached = sections.get(heading);
      if (cached) return cached;
      var level = headingLevel(heading);
      var nodes = [];
      var node = heading.nextElementSibling;
      while (node) {
        if (/^H[1-6]$/.test(node.tagName) && headingLevel(node) <= level) {
          break;
        }
        nodes.push(node);
        node = node.nextElementSibling;
      }
      sections.set(heading, nodes);
      return nodes;
    }

    var managed = [];
    headings.forEach(function (heading) {
      sectionNodes(heading).forEach(function (node) {
        managed.push(node);
      });
    });

    function headingLabel(heading) {
      var clone = heading.cloneNode(true);
      var button = clone.querySelector('.heading-toggle');
      if (button) button.parentNode.removeChild(button);
      return (clone.textContent || '').replace(/\s+/g, ' ').trim() || '标题';
    }

    function applyStates() {
      managed.forEach(function (node) {
        node.classList.remove('heading-collapsed');
      });
      headings.forEach(function (heading) {
        var collapsed = states.get(heading) === true;
        var button = heading.querySelector('.heading-toggle');
        if (button) {
          button.setAttribute('aria-expanded', String(!collapsed));
          button.setAttribute(
            'aria-label',
            (collapsed ? '展开' : '折叠') +
              '“' +
              labels.get(heading) +
              '”下的内容'
          );
        }
        if (collapsed) {
          sectionNodes(heading).forEach(function (node) {
            node.classList.add('heading-collapsed');
          });
        }
      });
    }

    function reveal(id) {
      if (!id) return;
      var target = document.getElementById(id);
      if (!target || !content.contains(target)) return;
      var changed = false;
      headings.forEach(function (heading) {
        if (states.get(heading) !== true) return;
        var containsTarget = sectionNodes(heading).some(function (node) {
          return node === target || node.contains(target);
        });
        if (heading === target || containsTarget) {
          states.set(heading, false);
          changed = true;
        }
      });
      if (changed) {
        applyStates();
        if (typeof target.scrollIntoView === 'function') {
          target.scrollIntoView();
        }
      }
    }

    function revealHash() {
      if (location.hash.length > 1) {
        reveal(decodeHash(location.hash.slice(1)));
      }
    }

    headings.forEach(function (heading) {
      if (!sectionNodes(heading).length) return;
      var button = document.createElement('button');
      button.className = 'heading-toggle';
      button.type = 'button';
      button.setAttribute('aria-expanded', 'true');
      button.innerHTML = '<span class="chevron" aria-hidden="true"></span>';
      button.addEventListener('click', function (event) {
        event.preventDefault();
        event.stopPropagation();
        states.set(heading, states.get(heading) !== true);
        applyStates();
      });
      heading.insertBefore(button, heading.firstChild);
      labels.set(heading, headingLabel(heading));
    });

    applyStates();

    document.addEventListener('click', function (event) {
      var link = event.target.closest
        ? event.target.closest('a[href^="#"]')
        : null;
      if (!link) return;
      var href = link.getAttribute('href');
      if (!href || href.length < 2) return;
      reveal(decodeHash(href.slice(1)));
    });
    window.addEventListener('hashchange', revealHash);
    revealHash();
  }

  if (body.classList.contains('collapse-headings')) {
    var content = document.querySelector('.content');
    if (content) initHeadingCollapse(content);
  }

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
