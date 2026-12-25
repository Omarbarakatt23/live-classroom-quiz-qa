/* Host Control Room: 2-second stateless polling + smooth Chart.js bar updates */
(() => {
  const ROOM_CODE = window.ROOM_CODE;
  const POLL_INTERVAL_MS = 2000;

  let pollChart = null;
  let isFetching = false;
  let lastQuestionKey = "";

  const els = {
    participantCount: document.getElementById("participantCount"),
    activeStatusLabel: document.getElementById("activeStatusLabel"),
    activeQuestionPrompt: document.getElementById("activeQuestionPrompt"),
    activeVoteTotal: document.getElementById("activeVoteTotal"),
    chartEmptyState: document.getElementById("chartEmptyState"),
    chartWrapper: document.getElementById("chartWrapper"),
    pollChartCanvas: document.getElementById("pollChart"),
    correctAnswerBadge: document.getElementById("correctAnswerBadge"),
    questionList: document.getElementById("questionList"),
    leaderboardContainer: document.getElementById("leaderboardContainer"),
    qaModerationList: document.getElementById("qaModerationList"),
    qaCountBadge: document.getElementById("qaCountBadge"),
    exportReportBtn: document.getElementById("exportReportBtn"),
    exportSpinner: document.getElementById("exportSpinner"),
    exportIcon: document.getElementById("exportIcon"),
    exportAlertContainer: document.getElementById("exportAlertContainer"),
    closeVotingBtn: document.getElementById("closeVotingBtn"),
    copyCodeBtn: document.getElementById("copyCodeBtn"),
    addQuestionForm: document.getElementById("addQuestionForm"),
    addQuestionError: document.getElementById("addQuestionError"),
  };

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }

  function formatSeconds(ms) {
    if (!ms || ms <= 0) return "—";
    return `${(ms / 1000).toFixed(1)}s`;
  }

  function updatePollChart(activeQ) {
    if (!activeQ) {
      els.activeStatusLabel.textContent = "Voting Closed";
      els.activeStatusLabel.className = "text-uppercase small fw-bold text-secondary";
      els.activeQuestionPrompt.textContent = "No active question right now";
      els.activeVoteTotal.textContent = "0";
      els.chartEmptyState.classList.remove("d-none");
      els.chartWrapper.classList.add("d-none");
      els.correctAnswerBadge.classList.add("d-none");
      lastQuestionKey = "";
      return;
    }

    els.activeStatusLabel.textContent = "Live Now";
    els.activeStatusLabel.className = "text-uppercase small fw-bold text-success";
    els.activeQuestionPrompt.textContent = activeQ.prompt;
    els.activeVoteTotal.textContent = String(activeQ.total_votes);
    els.chartEmptyState.classList.add("d-none");
    els.chartWrapper.classList.remove("d-none");

    const keys = Object.keys(activeQ.options);
    const labels = keys.map((k) => `${k}: ${activeQ.options[k]}`);
    const values = keys.map((k) => activeQ.counts[k] || 0);
    const bgColors = keys.map((k) =>
      activeQ.correct_option && k === activeQ.correct_option
        ? "rgba(25, 135, 84, 0.85)"
        : "rgba(79, 70, 229, 0.82)"
    );
    const borderColors = keys.map((k) =>
      activeQ.correct_option && k === activeQ.correct_option
        ? "rgba(25, 135, 84, 1)"
        : "rgba(67, 56, 202, 1)"
    );

    const questionKey = `${activeQ.id}|${labels.join("||")}`;
    if (!pollChart) {
      pollChart = new Chart(els.pollChartCanvas.getContext("2d"), {
        type: "bar",
        data: {
          labels,
          datasets: [
            {
              label: "Votes",
              data: values,
              backgroundColor: bgColors,
              borderColor: borderColors,
              borderWidth: 2,
              borderRadius: 8,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          animation: { duration: 400 },
          plugins: {
            legend: { display: false },
            tooltip: {
              callbacks: {
                label: (ctx) => {
                  const total = ctx.dataset.data.reduce((a, b) => a + b, 0);
                  const pct = total > 0 ? Math.round((ctx.raw / total) * 100) : 0;
                  return `${ctx.raw} vote(s) (${pct}%)`;
                },
              },
            },
          },
          scales: {
            y: {
              beginAtZero: true,
              ticks: { stepSize: 1, precision: 0 },
              grid: { color: "rgba(148, 163, 184, 0.2)" },
            },
            x: {
              grid: { display: false },
              ticks: {
                callback: function (value) {
                  const label = this.getLabelForValue(value);
                  return label.length > 26 ? `${label.slice(0, 24)}…` : label;
                },
              },
            },
          },
        },
      });
      lastQuestionKey = questionKey;
    } else {
      if (questionKey !== lastQuestionKey) {
        pollChart.data.labels = labels;
        lastQuestionKey = questionKey;
      }
      pollChart.data.datasets[0].data = values;
      pollChart.data.datasets[0].backgroundColor = bgColors;
      pollChart.data.datasets[0].borderColor = borderColors;
      pollChart.update();
    }

    if (activeQ.correct_option) {
      els.correctAnswerBadge.classList.remove("d-none");
      els.correctAnswerBadge.innerHTML = `<span class="badge bg-success-subtle text-success-emphasis px-3 py-2">
        <i class="bi bi-check-circle-fill me-1"></i>Correct answer: Option ${escapeHtml(activeQ.correct_option)}
      </span>`;
    } else {
      els.correctAnswerBadge.classList.add("d-none");
    }
  }

  function renderQuestions(questions) {
    if (!questions || questions.length === 0) {
      els.questionList.innerHTML =
        '<div class="text-muted text-center py-3 small">No questions added yet. Click "Add Question" above.</div>';
      return;
    }

    els.questionList.innerHTML = questions
      .map((q, idx) => {
        const activeBadge = q.is_active
          ? '<span class="badge bg-success me-2">ACTIVE</span>'
          : "";
        const answerBadge = q.correct_option
          ? `<span class="badge bg-light text-dark border ms-1">Key: ${escapeHtml(q.correct_option)}</span>`
          : '<span class="badge bg-light text-muted border ms-1">Poll</span>';
        const btn = q.is_active
          ? `<button class="btn btn-sm btn-success fw-semibold" disabled>Live</button>`
          : `<button class="btn btn-sm btn-outline-primary fw-semibold js-activate-q" data-qid="${q.id}">
               <i class="bi bi-play-fill me-1"></i>Activate
             </button>`;
        return `
          <div class="border rounded-3 p-3 d-flex justify-content-between align-items-center gap-3 ${
            q.is_active ? "border-success bg-success-subtle bg-opacity-25" : "bg-white"
          }">
            <div>
              <div class="small text-muted mb-1">${activeBadge}Q${idx + 1} &bull; ${q.total_votes} votes ${answerBadge}</div>
              <div class="fw-semibold">${escapeHtml(q.prompt)}</div>
            </div>
            <div class="flex-shrink-0">${btn}</div>
          </div>`;
      })
      .join("");
  }

  function renderLeaderboard(rows) {
    if (!rows || rows.length === 0) {
      els.leaderboardContainer.innerHTML =
        '<div class="text-muted text-center py-3 small">No participants yet. Share the room code to begin!</div>';
      return;
    }

    const body = rows
      .slice(0, 10)
      .map((r) => {
        const pillClass =
          r.rank === 1
            ? "bg-warning text-dark"
            : r.rank === 2
              ? "bg-secondary text-white"
              : r.rank === 3
                ? "bg-warning-subtle text-warning-emphasis"
                : "bg-light text-muted";
        return `
          <tr>
            <td style="width: 44px;"><span class="rank-pill ${pillClass}">${r.rank}</span></td>
            <td class="fw-semibold">${escapeHtml(r.display_name)}</td>
            <td class="text-center">${r.correct_answers}/${r.total_votes}</td>
            <td class="text-end text-muted small">${formatSeconds(r.avg_response_ms)}</td>
            <td class="text-end fw-bold text-primary">${r.score}</td>
          </tr>`;
      })
      .join("");

    els.leaderboardContainer.innerHTML = `
      <div class="table-responsive">
        <table class="table table-sm align-middle mb-0">
          <thead class="table-light small text-muted">
            <tr>
              <th>#</th>
              <th>Student</th>
              <th class="text-center">Correct</th>
              <th class="text-end">Avg</th>
              <th class="text-end">Pts</th>
            </tr>
          </thead>
          <tbody>${body}</tbody>
        </table>
      </div>`;
  }

  function renderQAModeration(items) {
    els.qaCountBadge.textContent = String((items || []).length);
    if (!items || items.length === 0) {
      els.qaModerationList.innerHTML =
        '<div class="text-muted text-center py-3 small">No audience questions submitted yet.</div>';
      return;
    }

    els.qaModerationList.innerHTML = items
      .map((item) => {
        const cardClass = [
          "border rounded-3 p-3",
          item.is_pinned ? "qa-card-pinned" : "bg-white",
          item.is_answered ? "qa-card-answered" : "",
        ].join(" ");
        const badges = [
          item.is_pinned
            ? '<span class="badge bg-warning text-dark me-1"><i class="bi bi-pin-angle-fill me-1"></i>Pinned</span>'
            : "",
          item.is_answered
            ? '<span class="badge bg-success-subtle text-success-emphasis me-1"><i class="bi bi-check2-all me-1"></i>Answered</span>'
            : "",
        ].join("");
        return `
          <div class="${cardClass}">
            <div class="d-flex justify-content-between align-items-start gap-2 mb-2">
              <div class="small text-muted">
                ${badges}
                <strong class="text-dark">${escapeHtml(item.author_name)}</strong>
                &bull; ${escapeHtml(item.created_at)}
              </div>
              <span class="badge bg-primary-subtle text-primary">▲ ${item.upvotes_count}</span>
            </div>
            <p class="mb-2">${escapeHtml(item.content)}</p>
            <div class="d-flex gap-2">
              <button
                type="button"
                class="btn btn-sm ${item.is_pinned ? "btn-warning" : "btn-outline-warning"} js-mod-pin"
                data-qaid="${item.id}"
                data-pinned="${item.is_pinned}"
              >
                <i class="bi bi-pin-angle me-1"></i>${item.is_pinned ? "Unpin" : "Pin"}
              </button>
              <button
                type="button"
                class="btn btn-sm ${item.is_answered ? "btn-success" : "btn-outline-success"} js-mod-answer"
                data-qaid="${item.id}"
                data-answered="${item.is_answered}"
              >
                <i class="bi bi-check2-circle me-1"></i>${item.is_answered ? "Reopen" : "Mark Answered"}
              </button>
            </div>
          </div>`;
      })
      .join("");
  }

  async function fetchState() {
    if (isFetching) return;
    isFetching = true;
    try {
      const resp = await fetch(`/api/rooms/${encodeURIComponent(ROOM_CODE)}/state`, {
        cache: "no-store",
      });
      if (!resp.ok) return;
      const data = await resp.json();

      els.participantCount.textContent = String(data.room.participant_count);
      updatePollChart(data.active_question);
      renderQuestions(data.all_questions || []);
      renderLeaderboard(data.leaderboard || []);
      renderQAModeration(data.qa_questions || []);
    } catch (err) {
      console.error("Polling error:", err);
    } finally {
      isFetching = false;
    }
  }

  // Event delegation: activate question
  els.questionList.addEventListener("click", async (e) => {
    const btn = e.target.closest(".js-activate-q");
    if (!btn) return;
    const qid = btn.dataset.qid;
    btn.disabled = true;
    try {
      await fetch(`/api/host/rooms/${encodeURIComponent(ROOM_CODE)}/questions/${qid}/activate`, {
        method: "POST",
      });
      await fetchState();
    } finally {
      btn.disabled = false;
    }
  });

  // Event delegation: Q&A moderation
  els.qaModerationList.addEventListener("click", async (e) => {
    const pinBtn = e.target.closest(".js-mod-pin");
    const ansBtn = e.target.closest(".js-mod-answer");
    if (!pinBtn && !ansBtn) return;

    const btn = pinBtn || ansBtn;
    const qaId = btn.dataset.qaid;
    const payload = pinBtn
      ? { is_pinned: pinBtn.dataset.pinned !== "true" }
      : { is_answered: ansBtn.dataset.answered !== "true" };

    btn.disabled = true;
    try {
      await fetch(`/api/host/rooms/${encodeURIComponent(ROOM_CODE)}/qa/${qaId}/moderate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      await fetchState();
    } finally {
      btn.disabled = false;
    }
  });

  // Close voting
  els.closeVotingBtn.addEventListener("click", async () => {
    els.closeVotingBtn.disabled = true;
    try {
      await fetch(`/api/host/rooms/${encodeURIComponent(ROOM_CODE)}/questions/close`, {
        method: "POST",
      });
      await fetchState();
    } finally {
      els.closeVotingBtn.disabled = false;
    }
  });

  // Add new question
  els.addQuestionForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    els.addQuestionError.classList.add("d-none");

    const payload = {
      prompt: document.getElementById("qPrompt").value.trim(),
      option_a: document.getElementById("qOptA").value.trim(),
      option_b: document.getElementById("qOptB").value.trim(),
      option_c: document.getElementById("qOptC").value.trim(),
      option_d: document.getElementById("qOptD").value.trim(),
      correct_option: document.getElementById("qCorrect").value,
      activate_now: document.getElementById("qActivateNow").checked,
    };

    const resp = await fetch(`/api/host/rooms/${encodeURIComponent(ROOM_CODE)}/questions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const result = await resp.json();
    if (!resp.ok) {
      els.addQuestionError.textContent = result.error || "Failed to add question.";
      els.addQuestionError.classList.remove("d-none");
      return;
    }

    els.addQuestionForm.reset();
    document.getElementById("qActivateNow").checked = true;
    const collapseEl = document.getElementById("addQuestionCollapse");
    const bsCollapse = bootstrap.Collapse.getInstance(collapseEl);
    if (bsCollapse) bsCollapse.hide();
    await fetchState();
  });

  // Copy room code
  els.copyCodeBtn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(ROOM_CODE);
      els.copyCodeBtn.innerHTML = '<i class="bi bi-check-lg text-success"></i>';
      setTimeout(() => {
        els.copyCodeBtn.innerHTML = '<i class="bi bi-clipboard"></i>';
      }, 1500);
    } catch {
      // Clipboard API may be unavailable on non-HTTPS origins.
    }
  });

  // Export Session Report
  els.exportReportBtn.addEventListener("click", async () => {
    els.exportReportBtn.disabled = true;
    els.exportSpinner.classList.remove("d-none");
    els.exportIcon.classList.add("d-none");

    try {
      const resp = await fetch(`/api/host/rooms/${encodeURIComponent(ROOM_CODE)}/export`, {
        method: "POST",
      });
      const data = await resp.json();
      if (!resp.ok) {
        throw new Error(data.error || "Report export failed.");
      }

      const modeLabel = data.mode === "aws" ? "CloudFront / S3 + SNS" : "Local Export (Simulated SNS)";
      els.exportAlertContainer.innerHTML = `
        <div class="alert alert-success alert-dismissible fade show shadow-sm d-flex flex-wrap align-items-center justify-content-between gap-2" role="alert">
          <div>
            <i class="bi bi-check-circle-fill me-2"></i>
            <strong>Session report exported!</strong>
            <span class="badge bg-success-subtle text-success-emphasis ms-1">${escapeHtml(modeLabel)}</span>
            <div class="small text-muted mt-1">File: <code>${escapeHtml(data.filename)}</code></div>
          </div>
          <a href="${escapeHtml(data.download_url)}" target="_blank" rel="noopener" class="btn btn-sm btn-success fw-semibold">
            <i class="bi bi-download me-1"></i>Download CSV
          </a>
          <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>
        </div>`;
    } catch (err) {
      els.exportAlertContainer.innerHTML = `
        <div class="alert alert-danger alert-dismissible fade show shadow-sm" role="alert">
          <i class="bi bi-exclamation-triangle-fill me-2"></i>
          <strong>Export failed:</strong> ${escapeHtml(err.message)}
          <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>
        </div>`;
    } finally {
      els.exportReportBtn.disabled = false;
      els.exportSpinner.classList.add("d-none");
      els.exportIcon.classList.remove("d-none");
    }
  });

  fetchState();
  setInterval(fetchState, POLL_INTERVAL_MS);
})();
