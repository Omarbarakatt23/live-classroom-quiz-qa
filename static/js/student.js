/* Student Room: 2-second stateless polling for Live Poll/Quiz & Audience Q&A */
(() => {
  const ROOM_CODE = window.ROOM_CODE;
  const POLL_INTERVAL_MS = 2000;

  let isFetching = false;
  let currentActiveQuestionId = null;
  let isSubmittingVote = false;

  const els = {
    pollArea: document.getElementById("studentPollArea"),
    standingsCard: document.getElementById("studentStandingsCard"),
    studentLeaderboard: document.getElementById("studentLeaderboard"),
    myRankSummary: document.getElementById("myRankSummary"),
    qaForm: document.getElementById("qaSubmitForm"),
    qaContent: document.getElementById("qaContent"),
    qaAnonymous: document.getElementById("qaAnonymous"),
    qaSubmitBtn: document.getElementById("qaSubmitBtn"),
    qaError: document.getElementById("qaError"),
    qaList: document.getElementById("studentQaList"),
    qaCount: document.getElementById("studentQaCount"),
  };

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }

  function renderPollArea(activeQ, myVote) {
    if (!activeQ) {
      currentActiveQuestionId = null;
      els.pollArea.innerHTML = `
        <div class="text-center text-muted py-5">
          <i class="bi bi-hourglass-split display-4 d-block mb-3 text-primary opacity-75"></i>
          <h2 class="h5 fw-bold text-dark">Waiting for the next question...</h2>
          <p class="small mb-0">Stay on this screen — new questions appear automatically!</p>
        </div>`;
      return;
    }

    currentActiveQuestionId = activeQ.id;

    // Student has NOT voted yet: render large option buttons
    if (!myVote) {
      const optionButtons = Object.entries(activeQ.options)
        .map(
          ([key, label]) => `
            <button
              type="button"
              class="option-btn js-vote-btn"
              data-qid="${activeQ.id}"
              data-option="${escapeHtml(key)}"
            >
              <span class="option-key">${escapeHtml(key)}</span>
              <span class="fw-medium">${escapeHtml(label)}</span>
            </button>`
        )
        .join("");

      els.pollArea.innerHTML = `
        <div class="d-flex justify-content-between align-items-center mb-2">
          <span class="badge bg-success-subtle text-success-emphasis">
            <i class="bi bi-record-fill me-1"></i>Live Question
          </span>
          <span class="small text-muted">${activeQ.total_votes} votes in</span>
        </div>
        <h2 class="h4 fw-bold mb-4">${escapeHtml(activeQ.prompt)}</h2>
        <div class="vstack gap-3">${optionButtons}</div>
        <div id="voteError" class="text-danger small mt-3 d-none"></div>`;
      return;
    }

    // Student HAS voted: show feedback + live percentage bars
    let bannerHtml = "";
    if (activeQ.is_graded) {
      if (myVote.is_correct) {
        bannerHtml = `
          <div class="alert alert-success d-flex align-items-center gap-2 rounded-3 mb-3">
            <i class="bi bi-check-circle-fill fs-5"></i>
            <div><strong>Correct!</strong> You picked <strong>${escapeHtml(myVote.selected_option)}</strong> in ${(myVote.response_time_ms / 1000).toFixed(1)}s.</div>
          </div>`;
      } else {
        bannerHtml = `
          <div class="alert alert-danger d-flex align-items-center gap-2 rounded-3 mb-3">
            <i class="bi bi-x-circle-fill fs-5"></i>
            <div><strong>Not quite.</strong> You picked <strong>${escapeHtml(myVote.selected_option)}</strong>. Correct answer: <strong>${escapeHtml(activeQ.correct_option)}</strong>.</div>
          </div>`;
      }
    } else {
      bannerHtml = `
        <div class="alert alert-info d-flex align-items-center gap-2 rounded-3 mb-3">
          <i class="bi bi-check2-circle fs-5"></i>
          <div><strong>Vote recorded!</strong> You selected option <strong>${escapeHtml(myVote.selected_option)}</strong>.</div>
        </div>`;
    }

    const barsHtml = Object.entries(activeQ.options)
      .map(([key, label]) => {
        const count = activeQ.counts[key] || 0;
        const pct = activeQ.percentages[key] || 0;
        const isCorrect = activeQ.correct_option && key === activeQ.correct_option;
        const isMine = key === myVote.selected_option;
        const barColor = isCorrect ? "bg-success" : isMine ? "bg-primary" : "bg-secondary";
        const tag = isCorrect
          ? ' <span class="badge bg-success-subtle text-success-emphasis ms-1">Correct</span>'
          : isMine
            ? ' <span class="badge bg-primary-subtle text-primary ms-1">You</span>'
            : "";

        return `
          <div class="mb-3">
            <div class="d-flex justify-content-between small mb-1">
              <span class="fw-semibold">${escapeHtml(key)}: ${escapeHtml(label)}${tag}</span>
              <span class="text-muted">${pct}% (${count})</span>
            </div>
            <div class="progress rounded-pill" style="height: 12px;">
              <div class="progress-bar ${barColor}" style="width: ${pct}%;" role="progressbar"></div>
            </div>
          </div>`;
      })
      .join("");

    els.pollArea.innerHTML = `
      ${bannerHtml}
      <h2 class="h5 fw-bold mb-3">${escapeHtml(activeQ.prompt)}</h2>
      ${barsHtml}
      <div class="small text-muted text-end">${activeQ.total_votes} total votes</div>`;
  }

  function renderLeaderboard(rows, myParticipantId, myRank, totalCount) {
    if (!rows || rows.length === 0) {
      els.standingsCard.classList.add("d-none");
      return;
    }

    els.standingsCard.classList.remove("d-none");
    els.myRankSummary.textContent = myRank
      ? `Your rank: #${myRank.rank} of ${totalCount} (${myRank.score} pts)`
      : "";

    const body = rows
      .slice(0, 8)
      .map((r) => {
        const isMe = r.participant_id === myParticipantId;
        return `
          <tr class="${isMe ? "table-primary fw-semibold" : ""}">
            <td style="width: 40px;">#${r.rank}</td>
            <td>${escapeHtml(r.display_name)}${isMe ? ' <span class="badge bg-primary ms-1">You</span>' : ""}</td>
            <td class="text-center">${r.correct_answers}</td>
            <td class="text-end fw-bold">${r.score}</td>
          </tr>`;
      })
      .join("");

    els.studentLeaderboard.innerHTML = `
      <div class="table-responsive">
        <table class="table table-sm align-middle mb-0">
          <thead class="table-light small text-muted">
            <tr>
              <th>Rank</th>
              <th>Name</th>
              <th class="text-center">Correct</th>
              <th class="text-end">Points</th>
            </tr>
          </thead>
          <tbody>${body}</tbody>
        </table>
      </div>`;
  }

  function renderQAList(items) {
    els.qaCount.textContent = String((items || []).length);
    if (!items || items.length === 0) {
      els.qaList.innerHTML =
        '<div class="card border-0 shadow-sm rounded-4"><div class="card-body text-center text-muted py-4 small">No questions yet. Be the first to ask!</div></div>';
      return;
    }

    els.qaList.innerHTML = items
      .map((item) => {
        const cardClasses = [
          "card border-0 shadow-sm rounded-4",
          item.is_pinned ? "qa-card-pinned" : "",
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
        const upvoteBtnClass = item.has_upvoted ? "btn-primary" : "btn-outline-primary";

        return `
          <div class="${cardClasses}">
            <div class="card-body p-3 d-flex justify-content-between align-items-start gap-3">
              <div>
                <div class="small text-muted mb-1">
                  ${badges}
                  <strong class="text-dark">${escapeHtml(item.author_name)}</strong>
                  &bull; ${escapeHtml(item.created_at)}
                </div>
                <p class="mb-0">${escapeHtml(item.content)}</p>
              </div>
              <button
                type="button"
                class="btn btn-sm ${upvoteBtnClass} upvote-btn flex-shrink-0 js-upvote-btn"
                data-qaid="${item.id}"
                aria-label="Upvote question"
              >
                <div><i class="bi bi-caret-up-fill"></i></div>
                <div class="lh-1">${item.upvotes_count}</div>
              </button>
            </div>
          </div>`;
      })
      .join("");
  }

  async function fetchState() {
    if (isFetching || isSubmittingVote) return;
    isFetching = true;
    try {
      const resp = await fetch(`/api/rooms/${encodeURIComponent(ROOM_CODE)}/state`, {
        cache: "no-store",
      });
      if (!resp.ok) return;
      const data = await resp.json();

      renderPollArea(data.active_question, data.my_vote);
      renderLeaderboard(
        data.leaderboard || [],
        data.my_participant_id,
        data.my_rank,
        data.leaderboard_total || 0
      );
      renderQAList(data.qa_questions || []);
    } catch (err) {
      console.error("Student polling error:", err);
    } finally {
      isFetching = false;
    }
  }

  // Vote submission
  els.pollArea.addEventListener("click", async (e) => {
    const btn = e.target.closest(".js-vote-btn");
    if (!btn || isSubmittingVote) return;

    const qid = Number(btn.dataset.qid);
    const option = btn.dataset.option;

    isSubmittingVote = true;
    els.pollArea.querySelectorAll(".js-vote-btn").forEach((b) => (b.disabled = true));

    try {
      const resp = await fetch(`/api/rooms/${encodeURIComponent(ROOM_CODE)}/vote`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question_id: qid, selected_option: option }),
      });
      const result = await resp.json();
      if (!resp.ok && resp.status !== 409) {
        const errBox = document.getElementById("voteError");
        if (errBox) {
          errBox.textContent = result.error || "Could not submit vote.";
          errBox.classList.remove("d-none");
        }
        els.pollArea.querySelectorAll(".js-vote-btn").forEach((b) => (b.disabled = false));
        return;
      }
    } finally {
      isSubmittingVote = false;
    }

    await fetchState();
  });

  // Q&A submission
  els.qaForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    els.qaError.classList.add("d-none");

    const content = els.qaContent.value.trim();
    if (!content) return;

    els.qaSubmitBtn.disabled = true;
    try {
      const resp = await fetch(`/api/rooms/${encodeURIComponent(ROOM_CODE)}/qa`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          content,
          is_anonymous: els.qaAnonymous.checked,
        }),
      });
      const result = await resp.json();
      if (!resp.ok) {
        els.qaError.textContent = result.error || "Failed to send question.";
        els.qaError.classList.remove("d-none");
        return;
      }
      els.qaContent.value = "";
      els.qaAnonymous.checked = false;
      await fetchState();
    } finally {
      els.qaSubmitBtn.disabled = false;
    }
  });

  // Q&A upvote toggle
  els.qaList.addEventListener("click", async (e) => {
    const btn = e.target.closest(".js-upvote-btn");
    if (!btn) return;
    const qaId = btn.dataset.qaid;
    btn.disabled = true;
    try {
      await fetch(`/api/rooms/${encodeURIComponent(ROOM_CODE)}/qa/${qaId}/upvote`, {
        method: "POST",
      });
      await fetchState();
    } finally {
      btn.disabled = false;
    }
  });

  fetchState();
  setInterval(fetchState, POLL_INTERVAL_MS);
})();
