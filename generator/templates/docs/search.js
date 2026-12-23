/* Progressive enhancement only. Every page, anchor and code block works without this file. */
(function () {
  "use strict";

  function addCopyButtons() {
    var blocks = document.querySelectorAll("pre[data-copy]");
    Array.prototype.forEach.call(blocks, function (pre) {
      var wrap = document.createElement("div");
      wrap.className = "code-wrap";
      pre.parentNode.insertBefore(wrap, pre);
      wrap.appendChild(pre);
      var button = document.createElement("button");
      button.type = "button";
      button.className = "copy-btn";
      button.textContent = "Copy";
      button.setAttribute("aria-label", "Copy this example to the clipboard");
      var note = document.createElement("p");
      note.className = "copy-status";
      note.setAttribute("role", "status");
      wrap.appendChild(note);
      var timer = null;
      var succeed = function () {
        note.textContent = "";
        button.textContent = "Copied";
        window.clearTimeout(timer);
        timer = window.setTimeout(function () { button.textContent = "Copy"; }, 2000);
      };
      var fail = function (selected) {
        window.clearTimeout(timer);
        button.textContent = "Copy";
        note.textContent = selected
          ? "Copy did not work here. The example is selected: use your browser's or device's Copy action."
          : "Copy did not work here. Select the example and copy it by hand.";
      };
      var selectContents = function () {
        try {
          var range = document.createRange();
          range.selectNodeContents(pre);
          var sel = window.getSelection();
          sel.removeAllRanges();
          sel.addRange(range);
          return true;
        } catch (e) {
          return false;
        }
      };
      button.addEventListener("click", function () {
        note.textContent = "";
        var copyBySelection = function () {
          var selected = selectContents();
          var ok = false;
          if (selected) {
            try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
          }
          if (ok) { succeed(); } else { fail(selected); }
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
          var pending;
          try { pending = navigator.clipboard.writeText(pre.textContent); } catch (e) { copyBySelection(); return; }
          pending.then(succeed, copyBySelection);
          return;
        }
        copyBySelection();
      });
      wrap.appendChild(button);
    });
  }

  function addSearch() {
    var slot = document.getElementById("search-slot");
    var sections = document.querySelectorAll("section.setting[data-search]");
    if (!slot || !sections.length) { return; }
    var items = document.querySelectorAll("#toc li[data-key]");

    var form = document.createElement("div");
    form.className = "search";
    form.setAttribute("role", "search");
    var label = document.createElement("label");
    label.setAttribute("for", "setting-filter");
    label.textContent = "Filter settings";
    var input = document.createElement("input");
    input.type = "search";
    input.id = "setting-filter";
    input.setAttribute("autocomplete", "off");
    input.setAttribute("placeholder", "key, value or word");
    var status = document.createElement("p");
    status.className = "status";
    status.setAttribute("aria-live", "polite");
    status.setAttribute("role", "status");
    form.appendChild(label);
    form.appendChild(input);
    form.appendChild(status);
    slot.appendChild(form);

    var total = sections.length;
    function apply() {
      var terms = input.value.toLowerCase().split(/\s+/).filter(Boolean);
      var shown = 0;
      Array.prototype.forEach.call(sections, function (section) {
        var hay = section.getAttribute("data-search");
        var match = terms.every(function (t) { return hay.indexOf(t) !== -1; });
        section.hidden = !match;
        if (match) { shown += 1; }
      });
      Array.prototype.forEach.call(items, function (li) {
        var target = document.getElementById(li.getAttribute("data-key"));
        li.hidden = !!(target && target.hidden);
      });
      if (!terms.length) {
        status.textContent = "Showing all " + total + " settings.";
      } else if (shown === 0) {
        status.textContent = "No matches. Clear the filter to see all " + total + " settings.";
      } else {
        status.textContent = shown + " of " + total + " settings match.";
      }
    }
    input.addEventListener("input", apply);
    window.addEventListener("hashchange", function () {
      var target = document.getElementById(window.location.hash.slice(1));
      if (target && target.hidden) { input.value = ""; apply(); }
    });
    apply();
    var initial = document.getElementById(window.location.hash.slice(1));
    if (initial && initial.scrollIntoView) { initial.scrollIntoView(); }
  }

  addCopyButtons();
  addSearch();
})();
