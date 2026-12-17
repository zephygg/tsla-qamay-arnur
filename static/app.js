/* APEC PetroTechnic Service Desk — Client Validation, Pavilion Filter & Live SLA Countdown */

(function () {
  "use strict";

  const I18N = window.APEC_I18N || {};
  let currentSpeed = window.APEC_INITIAL_SPEED || 1;
  let tickTimer = null;

  // 1. Theme Switcher (Light / Dark)
  const themeBtn = document.getElementById("theme-toggle-btn");
  const themeIcon = document.getElementById("theme-icon");
  function syncThemeIcon() {
    const cur = document.documentElement.getAttribute("data-theme") || "light";
    if (themeIcon) themeIcon.textContent = cur === "dark" ? "☀️" : "🌙";
  }
  syncThemeIcon();
  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      const cur = document.documentElement.getAttribute("data-theme") || "light";
      const next = cur === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem("apec_theme", next);
      syncThemeIcon();
    });
  }

  // 2. Pavilion -> Room Dropdown Filter + Live ITIL Priority Preview (Request Form)
  const pavFilter = document.getElementById("pavilion_filter");
  const locSelect = document.getElementById("location_id");
  const critHint = document.getElementById("critical-room-hint");
  const descInput = document.getElementById("description");
  const descCounter = document.getElementById("desc-counter");

  if (pavFilter && locSelect) {
    const allOptions = Array.from(locSelect.querySelectorAll("option")).slice(1);
    pavFilter.addEventListener("change", function () {
      const chosen = pavFilter.value;
      const currentVal = locSelect.value;
      allOptions.forEach(function (opt) {
        const match = chosen === "ALL" || opt.getAttribute("data-pavilion") === chosen;
        opt.hidden = !match;
        opt.disabled = !match;
      });
      const selectedOpt = locSelect.options[locSelect.selectedIndex];
      if (selectedOpt && selectedOpt.disabled && currentVal !== "") {
        locSelect.value = "";
      }
      updatePriorityPreview();
    });
  }

  const MATRIX = {
    high: { high: "P1", medium: "P2", low: "P3" },
    medium: { high: "P2", medium: "P3", low: "P4" },
    low: { high: "P3", medium: "P4", low: "P4" }
  };
  const ORDER = ["P1", "P2", "P3", "P4"];

  function updatePriorityPreview() {
    const badge = document.getElementById("preview-prio-badge");
    const reasonEl = document.getElementById("preview-prio-reason");
    if (!badge || !reasonEl) return;

    const impRadio = document.querySelector('input[name="impact"]:checked');
    const urgRadio = document.querySelector('input[name="urgency"]:checked');
    const imp = impRadio ? impRadio.value : "medium";
    const urg = urgRadio ? urgRadio.value : "medium";
    let prio = MATRIX[imp][urg];
    let reason = imp.charAt(0).toUpperCase() + imp.slice(1) + " impact + " + urg + " urgency → " + prio;

    let isCrit = false;
    if (locSelect && locSelect.selectedIndex > 0) {
      const opt = locSelect.options[locSelect.selectedIndex];
      isCrit = opt.getAttribute("data-critical") === "1";
    }
    if (critHint) {
      critHint.classList.toggle("hidden", !isCrit);
    }
    if (isCrit) {
      const idx = ORDER.indexOf(prio);
      if (idx > 0) {
        const bumped = ORDER[idx - 1];
        reason += "; critical room → bumped to " + bumped;
        prio = bumped;
      } else {
        reason += "; critical room → remains P1";
      }
    }

    badge.textContent = prio;
    badge.className = "prio-badge prio-" + prio;
    reasonEl.textContent = reason;
  }

  if (locSelect) {
    locSelect.addEventListener("change", updatePriorityPreview);
    document.querySelectorAll('input[name="impact"], input[name="urgency"]').forEach(function (el) {
      el.addEventListener("change", updatePriorityPreview);
    });
    updatePriorityPreview();
  }

  if (descInput && descCounter) {
    const updateCount = function () {
      descCounter.textContent = descInput.value.length + " / 500";
    };
    descInput.addEventListener("input", updateCount);
    updateCount();
  }

  // Client-side form validation (FR1)
  const form = document.getElementById("maintenance-form");
  if (form) {
    form.addEventListener("submit", function (e) {
      let valid = true;
      const nameVal = (document.getElementById("client_name").value || "").trim();
      const emailVal = (document.getElementById("client_email").value || "").trim();
      const locVal = document.getElementById("location_id").value;
      const descVal = (document.getElementById("description").value || "").trim();

      const errName = document.getElementById("err-name");
      const errEmail = document.getElementById("err-email");
      const errLoc = document.getElementById("err-location");
      const errDesc = document.getElementById("err-description");
      [errName, errEmail, errLoc, errDesc].forEach(function (el) {
        if (el) el.textContent = "";
      });

      if (nameVal.length < 2 || nameVal.length > 60) {
        if (errName) errName.textContent = "Name must be 2–60 characters.";
        valid = false;
      }
      const emailRe = /^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$/;
      if (!emailRe.test(emailVal)) {
        if (errEmail) errEmail.textContent = "Enter a valid email address.";
        valid = false;
      }
      if (!locVal) {
        if (errLoc) errLoc.textContent = "Please choose a pavilion room.";
        valid = false;
      }
      if (descVal.length < 10 || descVal.length > 500) {
        if (errDesc) errDesc.textContent = "Description must be 10–500 characters.";
        valid = false;
      }

      if (!valid) {
        e.preventDefault();
      }
    });
  }

  // 3. Email Preview Modal (Admin View)
  const modal = document.getElementById("email-modal");
  const modalClose = document.getElementById("modal-close-btn");
  document.querySelectorAll(".preview-email-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      document.getElementById("modal-email-subject").textContent = btn.dataset.subject || "";
      document.getElementById("modal-email-to").textContent = btn.dataset.recipient || "";
      document.getElementById("modal-email-channel").textContent = btn.dataset.channel || "";
      document.getElementById("modal-email-time").textContent = btn.dataset.time || "";
      document.getElementById("modal-email-body").textContent = btn.dataset.body || "";
      if (modal) modal.classList.remove("hidden");
    });
  });
  if (modalClose && modal) {
    modalClose.addEventListener("click", function () {
      modal.classList.add("hidden");
    });
    modal.addEventListener("click", function (ev) {
      if (ev.target === modal) modal.classList.add("hidden");
    });
  }

  // 4. Live SLA Countdown & Demo Speed Controls (x1, x60, x600)
  function applySlaTickPayload(data) {
    const clockEl = document.getElementById("virtual-clock-display");
    const bizDot = document.getElementById("biz-hours-dot");
    if (clockEl && data.now_display) clockEl.textContent = data.now_display;
    if (bizDot) {
      bizDot.className = "status-dot " + (data.is_business_now ? "online" : "offline");
    }

    // Reload admin notification table automatically if a new 75% or breach alert fired during live demo!
    if (data.new_alerts && data.new_alerts > 0 && document.getElementById("notification-log")) {
      window.location.reload();
      return;
    }

    if (!data.tickets) return;
    Object.keys(data.tickets).forEach(function (tid) {
      const tk = data.tickets[tid];
      const card = document.getElementById("ticket-card-" + tid);
      if (card) {
        card.classList.remove("sla-left-accent-green", "sla-left-accent-yellow", "sla-left-accent-red");
        card.classList.add("sla-left-accent-" + tk.color);
      }

      const bar = document.querySelector('[data-sla-bar="' + tid + '"]');
      if (bar) {
        bar.style.width = tk.percent_capped + "%";
        bar.classList.remove("sla-bg-green", "sla-bg-yellow", "sla-bg-red");
        bar.classList.add("sla-bg-" + tk.color);
      }

      const pctLabel = document.querySelector('[data-sla-pct-label="' + tid + '"]');
      if (pctLabel) pctLabel.textContent = tk.percent_used + "%";

      const chip = document.querySelector('[data-sla-chip="' + tid + '"]');
      if (chip) {
        chip.className = "sla-chip sla-chip-" + tk.color;
        if (tk.is_stopped) {
          chip.textContent = tk.is_breached ? (I18N.sla_breached_tag || "BREACHED") : (I18N.sla_stopped_tag || "COMPLETED");
        } else if (tk.is_paused) {
          chip.textContent = "⏸ " + (I18N.sla_paused_tag || "PAUSED");
        } else if (tk.is_breached) {
          chip.textContent = "⚠ " + (I18N.sla_breached_tag || "BREACHED");
        } else {
          chip.textContent = tk.percent_used + "% SLA";
        }
      }

      const detail = document.querySelector('[data-sla-detail="' + tid + '"]');
      if (detail) {
        if (tk.is_breached) {
          detail.innerHTML = "";
          const strong = document.createElement("strong");
          strong.className = "text-danger";
          strong.textContent = (I18N.sla_overdue_prefix || "Overdue by") + " " + tk.overdue_words;
          detail.appendChild(strong);
        } else if (!tk.is_stopped) {
          detail.innerHTML = "";
          const strong = document.createElement("strong");
          strong.textContent = tk.time_left_words + " ";
          detail.appendChild(strong);
          detail.appendChild(document.createTextNode(I18N.sla_left_suffix || "working time left"));
        }
      }

      const leftSpan = document.querySelector('[data-sla-left="' + tid + '"]');
      if (leftSpan) leftSpan.textContent = tk.time_left_words;

      const overSpan = document.querySelector('[data-sla-overdue="' + tid + '"]');
      if (overSpan) overSpan.textContent = tk.overdue_words;

      const deadSpan = document.querySelector('[data-sla-deadline="' + tid + '"]');
      if (deadSpan) deadSpan.textContent = tk.plain_deadline;
    });
  }

  function pollSlaTick() {
    fetch("/api/sla-tick", { headers: { "Accept": "application/json" } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) { if (data) applySlaTickPayload(data); })
      .catch(function () {});
  }

  function scheduleTicker() {
    if (tickTimer) clearInterval(tickTimer);
    const intervalMs = currentSpeed > 1 ? 1000 : 5000;
    tickTimer = setInterval(pollSlaTick, intervalMs);
  }
  scheduleTicker();

  document.querySelectorAll(".speed-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      const sp = parseInt(btn.getAttribute("data-speed"), 10);
      fetch("/api/demo/clock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ speed: sp })
      })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          currentSpeed = data.speed || sp;
          document.querySelectorAll(".speed-btn").forEach(function (b) {
            b.classList.toggle("active", parseInt(b.getAttribute("data-speed"), 10) === currentSpeed);
          });
          scheduleTicker();
          pollSlaTick();
        });
    });
  });

  const snapBtn = document.getElementById("btn-snap-workday");
  if (snapBtn) {
    snapBtn.addEventListener("click", function () {
      fetch("/api/demo/clock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "snap_workday" })
      }).then(function () { pollSlaTick(); });
    });
  }

  const advBtn = document.getElementById("btn-advance-30m");
  if (advBtn) {
    advBtn.addEventListener("click", function () {
      fetch("/api/demo/clock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "advance_30m" })
      }).then(function () { pollSlaTick(); });
    });
  }

  const resetBtn = document.getElementById("btn-reset-demo");
  if (resetBtn) {
    resetBtn.addEventListener("click", function () {
      if (resetBtn.disabled) return;
      resetBtn.disabled = true;
      if (tickTimer) clearInterval(tickTimer);
      fetch("/api/demo/reset", { method: "POST" })
        .then(function () { window.location.reload(); })
        .catch(function () { resetBtn.disabled = false; });
    });
  }
})();
