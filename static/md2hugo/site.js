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

(function () {
  'use strict';

  var HOVER_DELAY = 300;
  var CLOSE_DELAY = 200;
  var LONG_PRESS_DELAY = 400;
  var DELINK_DELAY = 200;
  var DELINK_RESTORE_DELAY = 1000;
  var MOVE_TOLERANCE = 10;
  var BLOCK_TAGS = {
    P: 1, LI: 1, BLOCKQUOTE: 1, PRE: 1, TABLE: 1,
    DIV: 1, SECTION: 1, DETAILS: 1, FIGURE: 1, DL: 1
  };

  var preview = null;
  var previewTitle = null;
  var previewBody = null;
  var openLink = null;
  var previewIsTouch = false;
  var docCache = new Map();
  var currentRequest = 0;
  var showTimer = null;
  var closeTimer = null;
  var longPressTimer = null;
  var pressLink = null;
  var pressHref = '';
  var pressStartX = 0;
  var pressStartY = 0;
  var delinkTimer = null;
  var delinkRestoreTimer = null;
  var delinkLink = null;
  var delinkHref = '';
  var suppressClickLink = null;
  var lastTouchTime = 0;

  function isTouchPointer(event) {
    if (event.pointerType === 'touch' || event.pointerType === 'pen') return true;
    if (event.sourceCapabilities && event.sourceCapabilities.firesTouchEvents) {
      return true;
    }
    // 部分手机浏览器的“桌面模式”会把触摸上报成 mouse；
    // 没有悬停能力的设备上按触摸处理，避免长按完全失效。
    return (
      navigator.maxTouchPoints > 0 &&
      window.matchMedia('(hover: none)').matches
    );
  }

  function closestLink(node) {
    while (node && node !== document) {
      if (node.nodeType === 1 && node.tagName === 'A') return node;
      node = node.parentNode;
    }
    return null;
  }

  function decodeHash(value) {
    try {
      return decodeURIComponent(value);
    } catch (error) {
      return value;
    }
  }

  function isPreviewableLink(link) {
    if (!link) return false;
    if (!link.closest || !link.closest('.content')) return false;
    if (link.closest('.link-preview')) return false;
    if (link.hasAttribute('download')) return false;
    var raw = link.getAttribute('href');
    if (!raw) raw = link.getAttribute('data-preview-href') || '';
    if (!raw || raw === '#') return false;
    var url;
    try {
      url = new URL(raw, location.href);
    } catch (error) {
      return false;
    }
    if (url.origin !== location.origin) return false;
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return false;
    if (raw.charAt(0) === '#') return raw.length > 1;
    if (url.pathname.charAt(url.pathname.length - 1) !== '/') return false;
    if (url.pathname === location.pathname && !url.hash) return false;
    return true;
  }

  function headingLevel(node) {
    return /^H[1-6]$/.test(node.tagName) ? Number(node.tagName.charAt(1)) : 0;
  }

  function cleanClone(node) {
    var clone = node.cloneNode(true);
    if (!clone || clone.nodeType !== 1) return clone;
    if (clone.id) clone.removeAttribute('id');
    var withIds = clone.querySelectorAll('[id]');
    for (var i = 0; i < withIds.length; i += 1) {
      withIds[i].removeAttribute('id');
    }
    var junk = clone.querySelectorAll('.heading-toggle, .block-anchor');
    for (var j = 0; j < junk.length; j += 1) {
      if (junk[j].parentNode) junk[j].parentNode.removeChild(junk[j]);
    }
    var collapsed = clone.querySelectorAll('.heading-collapsed');
    for (var k = 0; k < collapsed.length; k += 1) {
      collapsed[k].classList.remove('heading-collapsed');
    }
    if (clone.classList) clone.classList.remove('heading-collapsed');
    return clone;
  }

  function cloneSection(heading) {
    var level = headingLevel(heading);
    var fragment = document.createDocumentFragment();
    fragment.appendChild(cleanClone(heading));
    var node = heading.nextElementSibling;
    while (node) {
      var nodeLevel = headingLevel(node);
      if (nodeLevel && nodeLevel <= level) break;
      fragment.appendChild(cleanClone(node));
      node = node.nextElementSibling;
    }
    return fragment;
  }

  function closestBlock(node) {
    var current = node;
    while (current && current.nodeType === 1) {
      if (current.classList && current.classList.contains('content')) break;
      if (BLOCK_TAGS[current.tagName]) return current;
      current = current.parentNode;
    }
    return null;
  }

  function cloneBlock(target) {
    if (target.classList && target.classList.contains('block-anchor')) {
      var parent = target.parentNode;
      if (parent && parent.classList && parent.classList.contains('content')) {
        var next = target.nextElementSibling;
        return next ? cleanClone(next) : null;
      }
    }
    if (BLOCK_TAGS[target.tagName]) return cleanClone(target);
    var block = closestBlock(target);
    return block ? cleanClone(block) : null;
  }

  function pageOverview(doc) {
    var article = doc.querySelector('article.content') || doc.querySelector('.content');
    if (!article) return null;
    var fragment = document.createDocumentFragment();
    var skippedTitle = false;
    var children = article.children;
    for (var i = 0; i < children.length; i += 1) {
      var child = children[i];
      if (child.classList && child.classList.contains('subdocs')) break;
      if (!skippedTitle && headingLevel(child) === 1) {
        skippedTitle = true;
        continue;
      }
      fragment.appendChild(cleanClone(child));
    }
    return fragment.childNodes.length ? fragment : null;
  }

  function pageTitle(doc) {
    var heading =
      doc.querySelector('article.content h1') || doc.querySelector('.content h1');
    if (heading) {
      var text = (heading.textContent || '').replace(/\s+/g, ' ').trim();
      if (text) return text;
    }
    var title = doc.title || '';
    return title.split('·')[0].replace(/\s+/g, ' ').trim();
  }

  function fetchDocument(url) {
    if (docCache.has(url)) return docCache.get(url);
    var pending = fetch(url, { credentials: 'same-origin' })
      .then(function (response) {
        if (!response.ok) throw new Error('HTTP ' + response.status);
        return response.text();
      })
      .then(function (html) {
        return new DOMParser().parseFromString(html, 'text/html');
      });
    docCache.set(url, pending);
    pending.then(null, function () {
      docCache.delete(url);
    });
    return pending;
  }

  function ensurePreview() {
    if (preview) return;
    preview = document.createElement('div');
    preview.className = 'link-preview';
    preview.hidden = true;
    preview.setAttribute('role', 'dialog');
    preview.setAttribute('aria-label', '链接预览');

    var head = document.createElement('div');
    head.className = 'link-preview-head';

    previewTitle = document.createElement('a');
    previewTitle.className = 'link-preview-title';

    var close = document.createElement('button');
    close.className = 'link-preview-close';
    close.type = 'button';
    close.setAttribute('aria-label', '关闭预览');
    close.textContent = '×';
    close.addEventListener('click', closePreview);

    head.appendChild(previewTitle);
    head.appendChild(close);

    previewBody = document.createElement('div');
    previewBody.className = 'link-preview-body content';

    preview.appendChild(head);
    preview.appendChild(previewBody);
    document.body.appendChild(preview);

    preview.addEventListener('mouseenter', cancelCloseTimer);
    preview.addEventListener('mouseleave', scheduleCloseTimer);
  }

  function positionPreview(link, touch) {
    if (!preview || preview.hidden) return;
    if (touch) {
      preview.classList.add('is-touch');
      preview.style.left = '';
      preview.style.top = '';
      return;
    }
    preview.classList.remove('is-touch');
    var rect = link.getBoundingClientRect();
    var vw = document.documentElement.clientWidth || window.innerWidth;
    var vh = document.documentElement.clientHeight || window.innerHeight;
    var card = preview.getBoundingClientRect();
    var width = card.width || 420;
    var height = card.height || 120;
    var gap = 8;
    var margin = 12;
    var left = rect.left + rect.width / 2 - width / 2;
    left = Math.max(margin, Math.min(left, vw - width - margin));
    var top = rect.bottom + gap;
    if (top + height > vh - margin) {
      var above = rect.top - height - gap;
      top = above >= margin ? above : Math.max(margin, vh - height - margin);
    }
    preview.style.left = left + 'px';
    preview.style.top = top + 'px';
  }

  function cancelShowTimer() {
    if (showTimer) {
      clearTimeout(showTimer);
      showTimer = null;
    }
  }

  function cancelCloseTimer() {
    if (closeTimer) {
      clearTimeout(closeTimer);
      closeTimer = null;
    }
  }

  function closePreview() {
    cancelShowTimer();
    cancelCloseTimer();
    currentRequest += 1;
    openLink = null;
    if (preview) {
      preview.hidden = true;
      previewBody.innerHTML = '';
    }
  }

  function scheduleCloseTimer() {
    cancelShowTimer();
    if (closeTimer) clearTimeout(closeTimer);
    closeTimer = setTimeout(function () {
      closeTimer = null;
      closePreview();
    }, CLOSE_DELAY);
  }

  function absoluteUrl(value, baseUrl) {
    try {
      return new URL(value, baseUrl).href;
    } catch (error) {
      return value;
    }
  }

  function absoluteSrcset(value, baseUrl) {
    return value
      .split(',')
      .map(function (candidate) {
        var parts = candidate.trim().split(/\s+/);
        if (!parts[0]) return candidate;
        parts[0] = absoluteUrl(parts[0], baseUrl);
        return parts.join(' ');
      })
      .join(', ');
  }

  function absolutizeUrls(root, baseUrl) {
    var nodes = [];
    if (root.nodeType === 1) nodes.push(root);
    var found = root.querySelectorAll
      ? root.querySelectorAll('[href], [src], [poster], [srcset]')
      : [];
    for (var i = 0; i < found.length; i += 1) nodes.push(found[i]);
    for (var j = 0; j < nodes.length; j += 1) {
      var node = nodes[j];
      ['href', 'src', 'poster'].forEach(function (name) {
        var value = node.getAttribute(name);
        if (value) node.setAttribute(name, absoluteUrl(value, baseUrl));
      });
      var srcset = node.getAttribute('srcset');
      if (srcset) node.setAttribute('srcset', absoluteSrcset(srcset, baseUrl));
    }
  }

  function renderPreview(doc, url, hash) {
    var title = pageTitle(doc);
    if (title) previewTitle.textContent = title;
    previewTitle.href = url.href;

    var target = hash ? doc.getElementById(hash) : null;
    var fragment = null;
    if (target) {
      fragment = headingLevel(target) ? cloneSection(target) : cloneBlock(target);
    }
    if (!fragment) fragment = pageOverview(doc);

    previewBody.innerHTML = '';
    if (!fragment) {
      var note = document.createElement('p');
      note.className = 'link-preview-note';
      note.textContent = '没有可预览的内容';
      previewBody.appendChild(note);
      return;
    }
    absolutizeUrls(fragment, url.href);
    previewBody.appendChild(fragment);
  }

  function openPreview(link, touch, hrefOverride) {
    cancelShowTimer();
    cancelCloseTimer();
    ensurePreview();
    currentRequest += 1;
    var requestId = currentRequest;
    var url = new URL(hrefOverride || link.href, location.href);
    var fetchUrl = url.href.split('#')[0];
    var hash = url.hash ? decodeHash(url.hash.slice(1)) : '';
    var linkText = (link.textContent || '').replace(/\s+/g, ' ').trim();

    openLink = link;
    previewIsTouch = !!touch;
    preview.hidden = false;
    previewTitle.textContent = linkText || '预览';
    previewTitle.href = url.href;
    previewBody.innerHTML = '<p class="link-preview-note">加载中…</p>';
    positionPreview(link, previewIsTouch);

    fetchDocument(fetchUrl).then(
      function (doc) {
        if (requestId !== currentRequest || openLink !== link || preview.hidden) return;
        renderPreview(doc, url, hash);
        positionPreview(link, previewIsTouch);
      },
      function () {
        if (requestId !== currentRequest || openLink !== link || preview.hidden) return;
        previewBody.innerHTML = '';
        var note = document.createElement('p');
        note.className = 'link-preview-note';
        note.textContent = '无法加载预览';
        previewBody.appendChild(note);
        positionPreview(link, previewIsTouch);
      }
    );
  }

  function scheduleOpen(link) {
    cancelShowTimer();
    cancelCloseTimer();
    showTimer = setTimeout(function () {
      showTimer = null;
      openPreview(link, false);
    }, HOVER_DELAY);
  }

  function onLinkEnter() {
    if (Date.now() - lastTouchTime < 800) return;
    if (openLink === this && preview && !preview.hidden) {
      cancelCloseTimer();
      return;
    }
    scheduleOpen(this);
  }

  function onLinkLeave() {
    if (openLink === this || showTimer) scheduleCloseTimer();
  }

  var linkNodes = document.querySelectorAll('.content a[href]');
  for (var i = 0; i < linkNodes.length; i += 1) {
    var candidate = linkNodes[i];
    if (!isPreviewableLink(candidate)) continue;
    candidate.addEventListener('mouseenter', onLinkEnter);
    candidate.addEventListener('mouseleave', onLinkLeave);
  }

  function restoreDelink() {
    if (delinkTimer) {
      clearTimeout(delinkTimer);
      delinkTimer = null;
    }
    if (delinkRestoreTimer) {
      clearTimeout(delinkRestoreTimer);
      delinkRestoreTimer = null;
    }
    if (delinkLink) {
      if (delinkHref) delinkLink.setAttribute('href', delinkHref);
      delinkLink.removeAttribute('data-preview-href');
      delinkLink.classList.remove('link-preview-pressing');
      delinkLink = null;
      delinkHref = '';
    }
  }

  function clearLongPress() {
    if (longPressTimer) {
      clearTimeout(longPressTimer);
      longPressTimer = null;
    }
    pressLink = null;
    restoreDelink();
  }

  function startLongPress(link, x, y) {
    if (!link || !isPreviewableLink(link)) return;
    // pointerdown 与 touchstart 会先后触发，同一次按压不要重置计时器。
    if (longPressTimer && pressLink === link) return;
    clearLongPress();
    pressLink = link;
    pressHref = link.href;
    pressStartX = x;
    pressStartY = y;
    // 按住一小段时间后临时去掉 href，浏览器就不会再把它当链接
    // 弹出原生长按菜单/链接气泡；松手或超时后恢复。
    delinkTimer = setTimeout(function () {
      delinkTimer = null;
      if (!longPressTimer || pressLink !== link) return;
      var href = link.getAttribute('href');
      if (!href) return;
      delinkHref = href;
      delinkLink = link;
      link.setAttribute('data-preview-href', pressHref);
      link.removeAttribute('href');
      link.classList.add('link-preview-pressing');
      delinkRestoreTimer = setTimeout(restoreDelink, DELINK_RESTORE_DELAY);
    }, DELINK_DELAY);
    longPressTimer = setTimeout(function () {
      longPressTimer = null;
      if (document.visibilityState === 'hidden') return;
      // 清掉原生长按产生的文本选择，避免系统选择手柄/气泡挡住预览。
      if (window.getSelection) {
        try {
          window.getSelection().removeAllRanges();
        } catch (error) {
          /* ignore */
        }
      }
      suppressClickLink = link;
      openPreview(link, true, pressHref);
    }, LONG_PRESS_DELAY);
  }

  function moveLongPress(x, y) {
    if (!longPressTimer) return;
    if (
      Math.abs(x - pressStartX) > MOVE_TOLERANCE ||
      Math.abs(y - pressStartY) > MOVE_TOLERANCE
    ) {
      clearLongPress();
    }
  }

  document.addEventListener('pointerdown', function (event) {
    if (!isTouchPointer(event)) return;
    lastTouchTime = Date.now();
    suppressClickLink = null;
    if (event.button !== undefined && event.button !== 0) return;
    cancelShowTimer();
    cancelCloseTimer();
    startLongPress(closestLink(event.target), event.clientX, event.clientY);
  }, { passive: true });

  document.addEventListener('pointermove', function (event) {
    if (!isTouchPointer(event)) return;
    moveLongPress(event.clientX, event.clientY);
  }, { passive: true });

  document.addEventListener('pointerup', function (event) {
    if (!isTouchPointer(event)) return;
    clearLongPress();
  }, { passive: true });

  // 系统长按菜单接管时会发 pointercancel；此时手指仍按在链接上，
  // 不要在这里取消计时器，否则预览永远抢不过浏览器原生长按。

  document.addEventListener('touchstart', function (event) {
    lastTouchTime = Date.now();
    suppressClickLink = null;
    if (!event.touches || event.touches.length !== 1) {
      clearLongPress();
      return;
    }
    var touch = event.touches[0];
    cancelShowTimer();
    cancelCloseTimer();
    startLongPress(closestLink(event.target), touch.clientX, touch.clientY);
  }, { passive: true });

  document.addEventListener('touchmove', function (event) {
    if (!event.touches || !event.touches.length) return;
    var touch = event.touches[0];
    moveLongPress(touch.clientX, touch.clientY);
  }, { passive: true });

  document.addEventListener('touchend', clearLongPress);
  // 原生菜单弹出时也会触发 touchcancel，同样不能在这里取消预览。

  document.addEventListener('contextmenu', function (event) {
    if (Date.now() - lastTouchTime > 1500) return;
    var link = closestLink(event.target);
    if (link && isPreviewableLink(link)) {
      event.preventDefault();
      event.stopPropagation();
      event.stopImmediatePropagation();
    }
  });

  document.addEventListener('click', function (event) {
    if (!suppressClickLink) return;
    var link = closestLink(event.target);
    if (link === suppressClickLink) {
      event.preventDefault();
      event.stopPropagation();
    }
    suppressClickLink = null;
  }, true);

  document.addEventListener('pointerdown', function (event) {
    if (!preview || preview.hidden) return;
    if (preview.contains(event.target)) return;
    if (event.pointerType !== 'touch' && event.pointerType !== 'pen') {
      if (!previewIsTouch) return;
    }
    closePreview();
  }, true);

  function onPageScroll(event) {
    if (longPressTimer) clearLongPress();
    if (!preview || preview.hidden) return;
    if (preview.contains(event.target)) return;
    closePreview();
  }

  var main = document.querySelector('.main');
  if (main) main.addEventListener('scroll', onPageScroll, { passive: true });
  window.addEventListener('scroll', onPageScroll, { passive: true });

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && preview && !preview.hidden) closePreview();
  });

  window.addEventListener('resize', function () {
    if (preview && !preview.hidden && openLink) {
      positionPreview(openLink, previewIsTouch);
    }
  });
})();
