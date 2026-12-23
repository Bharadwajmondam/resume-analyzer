(function () {
  "use strict";

  // ==================== Helpers ====================

  function esc(val) {
    if (val === null || val === undefined) return "";
    return String(val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtDate(iso) {
    if (!iso) return "";
    return String(iso).slice(0, 19).replace("T", " ") + " UTC";
  }

  function scoreClass(score) {
    const n = Number(score) || 0;
    if (n >= 82) return "score-high";
    if (n >= 68) return "score-good";
    if (n >= 50) return "score-mid";
    return "score-low";
  }

  function scoreColor(score) {
    const n = Number(score) || 0;
    if (n >= 82) return "#e60012";
    if (n >= 68) return "#111111";
    if (n >= 50) return "#6b7280";
    return "#991b1b";
  }

  function renderScoreRing(score, size = 86, label = "MATCH") {
    const n = Math.max(0, Math.min(100, Number(score) || 0));
    const stroke = size >= 80 ? 8 : 6;
    const r = (size - stroke) / 2;
    const circ = 2 * Math.PI * r;
    const offset = circ - (n / 100) * circ;
    const color = scoreColor(n);
    const numSize = Math.round(size * 0.24);
    return `
      <div class="score-ring-wrap" style="width:${size}px;height:${size}px;">
        <svg width="${size}" height="${size}" style="transform:rotate(-90deg);">
          <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="#e5e7eb" stroke-width="${stroke}" />
          <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${color}" stroke-width="${stroke}"
                  stroke-dasharray="${circ.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}" stroke-linecap="round" />
        </svg>
        <div class="score-ring-text">
          <div class="score-ring-num" style="font-size:${numSize}px;color:${color};">${n.toFixed(0)}%</div>
          ${size >= 68 ? `<div class="score-ring-lbl">${esc(label)}</div>` : ""}
        </div>
      </div>
    `;
  }

  function toast(message, type = "info", duration = 3600) {
    const container = document.getElementById("toastContainer");
    if (!container) return;
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.innerHTML = `<span>${esc(message)}</span><button type="button" style="background:none;border:none;color:#fff;cursor:pointer;font-size:16px;line-height:1;">&times;</button>`;
    el.querySelector("button").addEventListener("click", () => el.remove());
    container.appendChild(el);
    setTimeout(() => {
      if (el.parentNode) el.remove();
    }, duration);
  }

  async function api(url, options = {}) {
    const opts = { ...options };
    if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== "string") {
      opts.headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(url, opts);
    let data = {};
    try {
      data = await resp.json();
    } catch (_err) {
      data = {};
    }
    if (!resp.ok) {
      throw new Error(data.error || `Request failed (${resp.status})`);
    }
    return data;
  }

  function renderNotifItem(n, allowDelete = false) {
    const statusCls = n.status === "sent" ? "badge-sent" : n.status === "failed" ? "badge-failed" : "badge-simulated";
    const modeLabel = n.delivery_mode === "aws_sns" ? "Amazon SNS" : "Local Simulation";
    return `
      <div class="notif-item" data-event-id="${esc(n.event_id)}">
        <div style="min-width:0;flex:1;">
          <div class="notif-subject">${esc(n.subject)}</div>
          <p class="notif-msg">${esc(n.message)}</p>
          <div class="notif-meta">
            <span><strong>Type:</strong> ${esc(String(n.event_type || "").replace(/_/g, " "))}</span>
            <span><strong>Channel:</strong> ${esc(modeLabel)}</span>
            ${n.sns_message_id ? `<span><strong>Msg ID:</strong> <code>${esc(n.sns_message_id)}</code></span>` : ""}
            <span>${esc(fmtDate(n.created_at))}</span>
          </div>
          ${n.error_message ? `<div class="text-sm" style="color:#b91c1c;margin-top:4px;">${esc(n.error_message)}</div>` : ""}
        </div>
        <div class="flex items-center gap-2">
          <span class="badge ${statusCls}">${esc(String(n.status || "simulated").toUpperCase())}</span>
          ${allowDelete ? `<button type="button" class="btn btn-ghost btn-sm btn-del-notif" data-id="${esc(n.event_id)}" title="Delete log">&times;</button>` : ""}
        </div>
      </div>
    `;
  }

  // ==================== Mobile Sidebar Toggle ====================

  function initSidebar() {
    const toggle = document.getElementById("menuToggle");
    const sidebar = document.getElementById("sidebar");
    const backdrop = document.getElementById("sidebarBackdrop");
    if (!toggle || !sidebar || !backdrop) return;
    const close = () => {
      sidebar.classList.remove("open");
      backdrop.classList.remove("open");
    };
    toggle.addEventListener("click", () => {
      sidebar.classList.toggle("open");
      backdrop.classList.toggle("open");
    });
    backdrop.addEventListener("click", close);
  }

  // ==================== Tag Chip Input Helper ====================

  function createTagInput(boxId, inputId) {
    const box = document.getElementById(boxId);
    const input = document.getElementById(inputId);
    let tags = [];

    function render() {
      box.querySelectorAll(".chip").forEach((c) => c.remove());
      tags.forEach((tag, idx) => {
        const chip = document.createElement("span");
        chip.className = "chip chip-pref";
        chip.innerHTML = `${esc(tag)} <button type="button" aria-label="Remove ${esc(tag)}">&times;</button>`;
        chip.querySelector("button").addEventListener("click", () => {
          tags.splice(idx, 1);
          render();
        });
        box.insertBefore(chip, input);
      });
    }

    function addRaw(raw) {
      String(raw || "")
        .split(/[,;\n]+/)
        .map((s) => s.trim())
        .filter(Boolean)
        .forEach((item) => {
          if (!tags.some((t) => t.toLowerCase() === item.toLowerCase())) {
            tags.push(item);
          }
        });
      render();
    }

    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === ",") {
        e.preventDefault();
        addRaw(input.value);
        input.value = "";
      } else if (e.key === "Backspace" && !input.value && tags.length) {
        tags.pop();
        render();
      }
    });
    input.addEventListener("blur", () => {
      if (input.value.trim()) {
        addRaw(input.value);
        input.value = "";
      }
    });

    return {
      get: () => [...tags],
      set: (list) => {
        tags = Array.isArray(list) ? [...list] : [];
        render();
      },
      flush: () => {
        if (input.value.trim()) {
          addRaw(input.value);
          input.value = "";
        }
      },
    };
  }

  // ==================== Page 1: Dashboard ====================

  async function initDashboard() {
    try {
      const data = await api("/api/dashboard");
      const k = data.kpis;
      document.getElementById("kpiTotalCandidates").textContent = k.total_candidates;
      document.getElementById("kpiStrongMatches").textContent = `${k.strong_matches} strong match(es) (≥80%)`;
      document.getElementById("kpiOpenJobs").textContent = k.open_jobs;
      document.getElementById("kpiTotalJobs").textContent = `${k.total_jobs} total job role(s)`;
      document.getElementById("kpiAvgScore").textContent = `${k.avg_score}%`;
      document.getElementById("kpiShortlisted").textContent = k.shortlisted_plus;
      document.getElementById("kpiNotifMeta").textContent = `${k.total_notifications} SNS alert(s) logged`;

      // Distribution chart
      const distEl = document.getElementById("scoreDistChart");
      const distBuckets = Array.isArray(data.score_distribution) ? data.score_distribution : [];
      if (!distBuckets.length || k.total_candidates === 0) {
        distEl.innerHTML = `<div class="text-muted text-sm" style="margin:auto;">Upload your first resume to view the real score distribution chart.</div>`;
      } else {
        const maxCount = Math.max(1, ...distBuckets.map((b) => b.count));
        const colors = ["#d1d5db", "#6b7280", "#111111", "#e60012"];
        distEl.innerHTML = distBuckets
          .map((b, i) => {
            const pct = Math.round((b.count / maxCount) * 100);
            return `
              <div class="dist-col">
                <div class="dist-count">${b.count}</div>
                <div class="dist-bar-wrap">
                  <div class="dist-bar" style="height:${b.count > 0 ? Math.max(8, pct) : 0}%;background:${colors[i]};"></div>
                </div>
                <div class="dist-label">${esc(b.label)}%</div>
              </div>
            `;
          })
          .join("");
      }

      // Pipeline funnel
      const funnelEl = document.getElementById("pipelineFunnel");
      const pipelineEntries = Object.entries(data.pipeline || {});
      if (!pipelineEntries.length || k.total_candidates === 0) {
        funnelEl.innerHTML = `<div class="text-muted text-sm">No candidates in the pipeline yet.</div>`;
      } else {
        const total = Math.max(1, k.total_candidates);
        const barColors = {
          New: "indigo",
          Shortlisted: "indigo",
          Interview: "teal",
          Offer: "emerald",
          Rejected: "rose",
        };
        funnelEl.innerHTML = pipelineEntries
          .map(([stage, count]) => {
            const pct = Math.round((count / total) * 100);
            return `
              <div class="bar-row">
                <div class="bar-label-line">
                  <span>${esc(stage)}</span>
                  <span>${count} (${pct}%)</span>
                </div>
                <div class="bar-track"><div class="bar-fill ${barColors[stage] || "indigo"}" style="width:${pct}%;"></div></div>
              </div>
            `;
          })
          .join("");
      }

      // Top candidates
      const tbody = document.getElementById("topCandidatesBody");
      if (!data.top_candidates.length) {
        tbody.innerHTML = `<tr><td colspan="5" class="text-muted">No candidates yet. Upload a resume to get started.</td></tr>`;
      } else {
        tbody.innerHTML = data.top_candidates
          .map(
            (c) => `
            <tr>
              <td>
                <a class="cand-cell-name" href="/candidates/${esc(c.candidate_id)}">${esc(c.name)}</a>
                <div class="cand-cell-sub">${c.years_experience} yrs exp &bull; ${esc(c.fit_label)}</div>
              </td>
              <td><span class="text-sm">${esc(c.job_title)}</span></td>
              <td><span class="score-pill ${scoreClass(c.overall_score)}">${c.overall_score}%</span></td>
              <td><span class="text-sm fw-600">${c.matched_required_count}/${c.total_required_count}</span></td>
              <td><span class="badge badge-${esc(c.status.toLowerCase())}">${esc(c.status)}</span></td>
            </tr>
          `
          )
          .join("");
      }

      // Recent notifications
      const notifList = document.getElementById("recentNotificationsList");
      if (!data.recent_notifications.length) {
        notifList.innerHTML = `<div class="card-body text-muted text-sm">No notifications recorded yet.</div>`;
      } else {
        notifList.innerHTML = data.recent_notifications.slice(0, 5).map((n) => renderNotifItem(n)).join("");
      }

      // Jobs table
      const jobsBody = document.getElementById("dashboardJobsBody");
      if (!data.jobs.length) {
        jobsBody.innerHTML = `<tr><td colspan="4" class="text-muted">No jobs created yet.</td></tr>`;
      } else {
        jobsBody.innerHTML = data.jobs
          .map(
            (j) => `
            <tr>
              <td>
                <a class="cand-cell-name" href="/candidates?job_id=${esc(j.job_id)}">${esc(j.title)}</a>
                <div class="cand-cell-sub">${esc(j.department)} &bull; ${esc(j.location)}</div>
              </td>
              <td><strong>${j.candidate_count}</strong></td>
              <td><span class="score-pill ${scoreClass(j.avg_score)}">${j.avg_score}%</span></td>
              <td><span class="badge badge-${esc(j.status.toLowerCase())}">${esc(j.status)}</span></td>
            </tr>
          `
          )
          .join("");
      }

      // Skills cloud
      const cloud = document.getElementById("topSkillsCloud");
      if (!data.top_skills.length) {
        cloud.innerHTML = `<span class="text-muted text-sm">No skills detected yet.</span>`;
      } else {
        cloud.innerHTML = data.top_skills
          .map(
            (s) =>
              `<a class="chip chip-pref" href="/candidates?skill=${encodeURIComponent(s.skill)}">${esc(s.skill)} <strong>(${s.count})</strong></a>`
          )
          .join("");
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // ==================== Page 2: Jobs CRUD ====================

  function initJobsPage() {
    const grid = document.getElementById("jobsGrid");
    const modal = document.getElementById("jobModal");
    const form = document.getElementById("jobForm");
    const reqTags = createTagInput("reqSkillsBox", "reqSkillInput");
    const prefTags = createTagInput("prefSkillsBox", "prefSkillInput");
    let jobsCache = [];

    function updateWeightSum() {
      const total =
        Number(document.getElementById("wSkills").value || 0) +
        Number(document.getElementById("wSemantic").value || 0) +
        Number(document.getElementById("wExperience").value || 0) +
        Number(document.getElementById("wEducation").value || 0);
      const badge = document.getElementById("weightSumBadge");
      badge.textContent = `Total: ${total}%`;
      badge.className = `badge ${total === 100 ? "badge-sent" : "badge-simulated"}`;
    }

    ["wSkills", "wSemantic", "wExperience", "wEducation"].forEach((id) => {
      document.getElementById(id).addEventListener("input", updateWeightSum);
    });

    function openModal(job = null) {
      form.reset();
      document.getElementById("jobIdInput").value = job ? job.job_id : "";
      document.getElementById("jobModalTitle").textContent = job ? "Edit Job Description" : "Create Job Description";
      document.getElementById("jobTitle").value = job ? job.title : "";
      document.getElementById("jobDepartment").value = job ? job.department : "Engineering";
      document.getElementById("jobLocation").value = job ? job.location : "Remote";
      document.getElementById("jobEmploymentType").value = job ? job.employment_type : "Full-Time";
      document.getElementById("jobSalary").value = job ? job.salary_range || "" : "";
      document.getElementById("jobMinExp").value = job ? job.min_experience : 2;
      document.getElementById("jobEducation").value = job ? job.education_level : "Bachelor";
      document.getElementById("jobStatus").value = job ? job.status : "Open";
      document.getElementById("jobDescription").value = job ? job.description : "";
      const w = (job && job.weights) || { skills: 40, semantic: 25, experience: 20, education: 15 };
      document.getElementById("wSkills").value = w.skills;
      document.getElementById("wSemantic").value = w.semantic;
      document.getElementById("wExperience").value = w.experience;
      document.getElementById("wEducation").value = w.education;
      reqTags.set(job ? job.required_skills : []);
      prefTags.set(job ? job.preferred_skills : []);
      updateWeightSum();
      modal.classList.add("open");
    }

    function closeModal() {
      modal.classList.remove("open");
    }

    document.getElementById("btnNewJob").addEventListener("click", () => openModal(null));
    document.getElementById("btnCloseJobModal").addEventListener("click", closeModal);
    document.getElementById("btnCancelJobModal").addEventListener("click", closeModal);
    modal.addEventListener("click", (e) => {
      if (e.target === modal) closeModal();
    });

    async function loadJobs() {
      try {
        const data = await api("/api/jobs");
        jobsCache = data.jobs || [];
        if (!jobsCache.length) {
          grid.innerHTML = `<div class="card" style="grid-column:1/-1;"><div class="empty-state"><h4>No job descriptions yet</h4><p>Create your first role to start ranking resumes.</p></div></div>`;
          return;
        }
        grid.innerHTML = jobsCache
          .map(
            (j) => `
            <article class="card job-card">
              <div class="job-card-body">
                <div class="flex items-center justify-between gap-2">
                  <h3 class="card-title" style="font-size:16.5px;">${esc(j.title)}</h3>
                  <span class="badge badge-${esc(j.status.toLowerCase())}">${esc(j.status)}</span>
                </div>
                <div class="job-meta-row">
                  <span>${esc(j.department)}</span>
                  <span>&bull; ${esc(j.location)}</span>
                  <span>&bull; ${j.min_experience}+ yrs</span>
                  <span>&bull; ${esc(j.education_level)}</span>
                  ${j.salary_range ? `<span>&bull; ${esc(j.salary_range)}</span>` : ""}
                </div>
                <p class="text-sm text-muted" style="margin:0 0 12px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;">
                  ${esc(j.description)}
                </p>
                <div class="text-sm fw-600 mb-3" style="margin-bottom:6px;">Required Skills</div>
                <div class="chip-list mb-3">
                  ${(j.required_skills || []).map((s) => `<span class="chip chip-pref">${esc(s)}</span>`).join("") || `<span class="text-muted text-sm">None specified</span>`}
                </div>
                <div class="flex items-center gap-3 text-sm" style="margin-top:12px;">
                  <span><strong>${j.candidate_count}</strong> candidate(s)</span>
                  <span>&bull; Avg Score: <strong>${j.avg_score}%</strong></span>
                  <span>&bull; Shortlisted+: <strong>${j.shortlisted_count}</strong></span>
                </div>
              </div>
              <div class="job-card-footer">
                <div class="flex gap-2">
                  <a href="/analyze?job_id=${esc(j.job_id)}" class="btn btn-primary btn-sm">Upload Resumes</a>
                  <a href="/candidates?job_id=${esc(j.job_id)}" class="btn btn-secondary btn-sm">View Pool</a>
                </div>
                <div class="flex gap-2">
                  <button type="button" class="btn btn-ghost btn-sm btn-edit-job" data-id="${esc(j.job_id)}">Edit</button>
                  <button type="button" class="btn btn-danger btn-sm btn-del-job" data-id="${esc(j.job_id)}">Delete</button>
                </div>
              </div>
            </article>
          `
          )
          .join("");

        grid.querySelectorAll(".btn-edit-job").forEach((btn) => {
          btn.addEventListener("click", () => {
            const found = jobsCache.find((x) => x.job_id === btn.dataset.id);
            if (found) openModal(found);
          });
        });
        grid.querySelectorAll(".btn-del-job").forEach((btn) => {
          btn.addEventListener("click", async () => {
            if (!confirm("Delete this job description? Existing candidate records remain viewable.")) return;
            try {
              await api(`/api/jobs/${btn.dataset.id}`, { method: "DELETE" });
              toast("Job deleted.", "success");
              loadJobs();
            } catch (err) {
              toast(err.message, "error");
            }
          });
        });
      } catch (err) {
        toast(err.message, "error");
      }
    }

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      reqTags.flush();
      prefTags.flush();
      const jobId = document.getElementById("jobIdInput").value;
      const payload = {
        title: document.getElementById("jobTitle").value.trim(),
        department: document.getElementById("jobDepartment").value.trim(),
        location: document.getElementById("jobLocation").value.trim(),
        employment_type: document.getElementById("jobEmploymentType").value,
        salary_range: document.getElementById("jobSalary").value.trim(),
        min_experience: Number(document.getElementById("jobMinExp").value || 0),
        education_level: document.getElementById("jobEducation").value,
        status: document.getElementById("jobStatus").value,
        description: document.getElementById("jobDescription").value.trim(),
        required_skills: reqTags.get(),
        preferred_skills: prefTags.get(),
        weights: {
          skills: Number(document.getElementById("wSkills").value || 0),
          semantic: Number(document.getElementById("wSemantic").value || 0),
          experience: Number(document.getElementById("wExperience").value || 0),
          education: Number(document.getElementById("wEducation").value || 0),
        },
      };
      const btn = document.getElementById("btnSaveJob");
      btn.disabled = true;
      try {
        if (jobId) {
          const res = await api(`/api/jobs/${jobId}`, { method: "PUT", body: payload });
          toast(res.message || "Job updated.", "success");
        } else {
          const res = await api("/api/jobs", { method: "POST", body: payload });
          toast(res.message || "Job created & SNS event logged.", "success");
        }
        closeModal();
        loadJobs();
      } catch (err) {
        toast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });

    loadJobs();
  }

  // ==================== Page 3: Upload & Analyze ====================

  function initAnalyzePage() {
    const jobSelect = document.getElementById("analyzeJobSelect");
    const previewEl = document.getElementById("selectedJobPreview");
    const dropzone = document.getElementById("resumeDropzone");
    const fileInput = document.getElementById("resumeFileInput");
    const filesListEl = document.getElementById("selectedFilesList");
    const form = document.getElementById("analyzeForm");
    const tabUploadBtn = document.getElementById("tabUploadBtn");
    const tabPasteBtn = document.getElementById("tabPasteBtn");
    const uploadTab = document.getElementById("uploadTab");
    const pasteTab = document.getElementById("pasteTab");
    const resultsSection = document.getElementById("analysisResultsSection");
    const resultsContainer = document.getElementById("analysisResultsContainer");

    let jobs = [];
    let selectedFiles = [];
    let activeTab = "upload";

    tabUploadBtn.addEventListener("click", () => {
      activeTab = "upload";
      tabUploadBtn.classList.add("active");
      tabPasteBtn.classList.remove("active");
      uploadTab.style.display = "block";
      pasteTab.style.display = "none";
    });
    tabPasteBtn.addEventListener("click", () => {
      activeTab = "paste";
      tabPasteBtn.classList.add("active");
      tabUploadBtn.classList.remove("active");
      pasteTab.style.display = "block";
      uploadTab.style.display = "none";
    });

    function renderJobPreview() {
      const job = jobs.find((j) => j.job_id === jobSelect.value);
      if (!job) {
        previewEl.innerHTML = `<div class="text-muted text-sm">Select a job description to inspect its scoring criteria.</div>`;
        return;
      }
      const w = job.weights || { skills: 40, semantic: 25, experience: 20, education: 15 };
      previewEl.innerHTML = `
        <h4 style="margin:0 0 4px;font-size:15.5px;">${esc(job.title)}</h4>
        <div class="text-muted text-sm mb-3">${esc(job.department)} &bull; ${esc(job.location)} &bull; ${job.min_experience}+ yrs &bull; ${esc(job.education_level)}</div>
        <div class="text-sm fw-600 mb-3" style="margin-bottom:6px;">Required Skills</div>
        <div class="chip-list mb-3">
          ${(job.required_skills || []).map((s) => `<span class="chip chip-pref">${esc(s)}</span>`).join("") || `<span class="text-muted text-sm">None</span>`}
        </div>
        <div class="text-sm fw-600 mb-3" style="margin-bottom:6px;">Preferred Skills</div>
        <div class="chip-list mb-3">
          ${(job.preferred_skills || []).map((s) => `<span class="chip">${esc(s)}</span>`).join("") || `<span class="text-muted text-sm">None</span>`}
        </div>
        <div class="text-sm fw-600 mb-3" style="margin:12px 0 6px;">Scoring Weights</div>
        <div class="bar-row"><div class="bar-label-line"><span>Skills</span><span>${w.skills}%</span></div><div class="bar-track"><div class="bar-fill indigo" style="width:${w.skills}%"></div></div></div>
        <div class="bar-row"><div class="bar-label-line"><span>Semantic Fit</span><span>${w.semantic}%</span></div><div class="bar-track"><div class="bar-fill teal" style="width:${w.semantic}%"></div></div></div>
        <div class="bar-row"><div class="bar-label-line"><span>Experience</span><span>${w.experience}%</span></div><div class="bar-track"><div class="bar-fill emerald" style="width:${w.experience}%"></div></div></div>
        <div class="bar-row"><div class="bar-label-line"><span>Edu &amp; Quality</span><span>${w.education}%</span></div><div class="bar-track"><div class="bar-fill amber" style="width:${w.education}%"></div></div></div>
      `;
    }

    function renderSelectedFiles() {
      if (!selectedFiles.length) {
        filesListEl.innerHTML = "";
        return;
      }
      filesListEl.innerHTML = selectedFiles
        .map(
          (f, i) => `
          <div class="selected-file-item">
            <span><strong>${esc(f.name)}</strong> <span class="text-muted text-sm">(${(f.size / 1024).toFixed(1)} KB)</span></span>
            <button type="button" class="btn btn-ghost btn-sm" data-idx="${i}">&times;</button>
          </div>
        `
        )
        .join("");
      filesListEl.querySelectorAll("button").forEach((btn) => {
        btn.addEventListener("click", () => {
          selectedFiles.splice(Number(btn.dataset.idx), 1);
          renderSelectedFiles();
        });
      });
    }

    function addFiles(fileList) {
      Array.from(fileList).forEach((f) => {
        const ext = f.name.split(".").pop().toLowerCase();
        if (!["pdf", "docx", "txt", "md"].includes(ext)) {
          toast(`Skipped unsupported file: ${f.name}`, "error");
          return;
        }
        selectedFiles.push(f);
      });
      renderSelectedFiles();
    }

    dropzone.addEventListener("click", () => fileInput.click());
    fileInput.addEventListener("change", () => {
      addFiles(fileInput.files);
      fileInput.value = "";
    });
    ["dragenter", "dragover"].forEach((ev) => {
      dropzone.addEventListener(ev, (e) => {
        e.preventDefault();
        dropzone.classList.add("dragover");
      });
    });
    ["dragleave", "drop"].forEach((ev) => {
      dropzone.addEventListener(ev, (e) => {
        e.preventDefault();
        dropzone.classList.remove("dragover");
      });
    });
    dropzone.addEventListener("drop", (e) => {
      if (e.dataTransfer && e.dataTransfer.files) addFiles(e.dataTransfer.files);
    });

    document.getElementById("btnFillSampleResume").addEventListener("click", () => {
      document.getElementById("pastedResumeText").value = `Vikram Deshmukh
Hyderabad, India | vikram.deshmukh@cloudnative.dev | +91 98660 44321
linkedin.com/in/vikram-deshmukh | github.com/vikram-aws

Summary
Cloud & Python Engineer with 5.5 years of experience architecting scalable Flask REST APIs, Amazon DynamoDB backends, and event-driven AWS SNS pipelines deployed on EC2 with least-privilege IAM roles.

Experience
Senior Backend Engineer | CloudBridge Tech | Mar 2022 - Present
- Architected Python Flask APIs on Amazon EC2 behind Nginx, serving 22,000 requests/minute at 99.97% availability.
- Built Boto3 DynamoDB repositories with GSIs reducing query latency by 48%.
- Implemented Amazon SNS real-time alerts for anomaly detection and operational notifications.
- Automated Docker image builds and Terraform infrastructure using GitHub Actions CI/CD pipelines.
- Enforced least-privilege IAM instance profiles across staging and production accounts.

Software Engineer | DataNest | Jun 2019 - Feb 2022
- Developed Python REST APIs with PostgreSQL, Redis, and automated Pytest suites covering 92% of code paths.
- Monitored services with CloudWatch dashboards and reduced incident MTTR by 35%.

Skills
Python, Flask, AWS, EC2, DynamoDB, SNS, IAM, Boto3, REST APIs, Docker, Kubernetes, Terraform, CI/CD, GitHub Actions, CloudWatch, PostgreSQL, Linux, Git, Pytest

Education
Bachelor of Technology in Computer Science | Osmania University | 2015 - 2019`;
      toast("Sample resume loaded.", "info");
    });

    jobSelect.addEventListener("change", renderJobPreview);

    api("/api/jobs")
      .then((data) => {
        jobs = data.jobs || [];
        if (!jobs.length) {
          jobSelect.innerHTML = `<option value="">No jobs found — create one first</option>`;
          return;
        }
        jobSelect.innerHTML = jobs
          .map((j) => `<option value="${esc(j.job_id)}">${esc(j.title)} (${esc(j.status)})</option>`)
          .join("");
        const pre = jobSelect.dataset.preselect;
        if (pre && jobs.some((j) => j.job_id === pre)) jobSelect.value = pre;
        renderJobPreview();
      })
      .catch((err) => toast(err.message, "error"));

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const jobId = jobSelect.value;
      if (!jobId) return toast("Select a target job description first.", "error");
      const btn = document.getElementById("btnRunAnalysis");
      const origHtml = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = `<span class="spinner"></span><span>Analyzing...</span>`;

      try {
        let res;
        if (activeTab === "upload") {
          if (!selectedFiles.length) throw new Error("Please drop or select at least one resume file.");
          const fd = new FormData();
          fd.append("job_id", jobId);
          fd.append("name", document.getElementById("overrideName").value.trim());
          fd.append("email", document.getElementById("overrideEmail").value.trim());
          selectedFiles.forEach((f) => fd.append("resumes", f));
          res = await api("/api/analyze", { method: "POST", body: fd });
        } else {
          const text = document.getElementById("pastedResumeText").value.trim();
          if (text.length < 30) throw new Error("Please paste at least 30 characters of resume text.");
          res = await api("/api/analyze", {
            method: "POST",
            body: {
              job_id: jobId,
              resume_text: text,
              name: document.getElementById("overrideName").value.trim(),
              email: document.getElementById("overrideEmail").value.trim(),
              filename: "pasted_resume.txt",
            },
          });
        }

        const msg =
          res.alerts_triggered > 0
            ? `${res.message} ${res.alerts_triggered} high-match SNS alert(s) triggered!`
            : res.message;
        toast(msg, "success", 5000);
        if (res.errors && res.errors.length) {
          res.errors.forEach((er) => toast(`${er.file}: ${er.error}`, "error", 5000));
        }

        resultsSection.style.display = "block";
        resultsContainer.innerHTML = (res.candidates || [])
          .map(
            (c) => `
            <article class="card">
              <div class="card-body">
                <div class="flex items-center justify-between gap-3 mb-3">
                  <div>
                    <h4 style="margin:0 0 3px;font-size:17px;">
                      <a href="/candidates/${esc(c.candidate_id)}" style="color:var(--text);">${esc(c.name)}</a>
                    </h4>
                    <div class="text-sm text-muted">${esc(c.email || "No email detected")} &bull; ${c.years_experience} yrs exp &bull; ${esc(c.education_level)}</div>
                    <div class="flex gap-2 mt-2" style="margin-top:6px;">
                      <span class="badge badge-new">${esc(c.fit_label)}</span>
                      <span class="chip">${esc(c.filename)}</span>
                    </div>
                  </div>
                  ${renderScoreRing(c.scores.overall, 78, "SCORE")}
                </div>
                <p class="text-sm text-muted" style="margin:0 0 12px;">${esc(c.summary)}</p>
                <div class="mb-3">
                  <div class="bar-row"><div class="bar-label-line"><span>Skills Match</span><span>${c.scores.skills}%</span></div><div class="bar-track"><div class="bar-fill indigo" style="width:${c.scores.skills}%"></div></div></div>
                  <div class="bar-row"><div class="bar-label-line"><span>Semantic / TF-IDF</span><span>${c.scores.semantic}%</span></div><div class="bar-track"><div class="bar-fill teal" style="width:${c.scores.semantic}%"></div></div></div>
                  <div class="bar-row"><div class="bar-label-line"><span>Experience Fit</span><span>${c.scores.experience}%</span></div><div class="bar-track"><div class="bar-fill emerald" style="width:${c.scores.experience}%"></div></div></div>
                  <div class="bar-row"><div class="bar-label-line"><span>Edu &amp; Quality</span><span>${c.scores.edu_quality}%</span></div><div class="bar-track"><div class="bar-fill amber" style="width:${c.scores.edu_quality}%"></div></div></div>
                </div>
                <div class="chip-list mb-3">
                  ${(c.matched_required || []).slice(0, 6).map((s) => `<span class="chip chip-match">&#10003; ${esc(s)}</span>`).join("")}
                  ${(c.missing_required || []).slice(0, 4).map((s) => `<span class="chip chip-missing">&times; ${esc(s)}</span>`).join("")}
                </div>
                ${(c.recommended_sections || []).length ? `
                  <div class="mb-3">
                    <div class="text-sm fw-600" style="margin-bottom:6px;">Recommended Resume Section Order</div>
                    <div class="chip-list">
                      ${c.recommended_sections.map((sec) => `<span class="chip ${sec.present ? "chip-match" : "chip-missing"}">${sec.order}. ${sec.present ? "&#10003;" : "&times;"} ${esc(sec.name)}</span>`).join("")}
                    </div>
                  </div>` : ""}
                ${(c.suggestions || []).length ? `
                  <div class="mb-3">
                    <div class="text-sm fw-600" style="margin-bottom:4px;">Improvement Suggestions</div>
                    <ul class="text-sm text-muted" style="margin:0;padding-left:18px;">
                      ${c.suggestions.slice(0, 4).map((s) => `<li style="margin-bottom:3px;">${esc(s)}</li>`).join("")}
                    </ul>
                  </div>` : ""}
                <div class="flex items-center justify-between">
                  <span class="text-sm text-muted">Skills: <strong>${c.scores.skills}%</strong> &bull; Semantic: <strong>${c.scores.semantic}%</strong></span>
                  <a href="/candidates/${esc(c.candidate_id)}" class="btn btn-primary btn-sm">Open Scorecard &rarr;</a>
                </div>
              </div>
            </article>
          `
          )
          .join("");

        selectedFiles = [];
        renderSelectedFiles();
        resultsSection.scrollIntoView({ behavior: "smooth", block: "start" });
      } catch (err) {
        toast(err.message, "error", 5000);
      } finally {
        btn.disabled = false;
        btn.innerHTML = origHtml;
      }
    });
  }

  // ==================== Page 4: Candidates List & Filters ====================

  function initCandidatesPage() {
    const params = new URLSearchParams(window.location.search);
    const searchEl = document.getElementById("filterSearch");
    const jobEl = document.getElementById("filterJob");
    const statusEl = document.getElementById("filterStatus");
    const eduEl = document.getElementById("filterEducation");
    const sortEl = document.getElementById("filterSort");
    const minScoreEl = document.getElementById("filterMinScore");
    const minScoreVal = document.getElementById("minScoreVal");
    const minExpEl = document.getElementById("filterMinExp");
    const skillEl = document.getElementById("filterSkill");
    const tbody = document.getElementById("candidatesTableBody");
    const cardsGrid = document.getElementById("candidatesCardsGrid");
    const tableCard = document.getElementById("candidatesTableCard");
    const bulkBar = document.getElementById("bulkBar");
    const bulkCount = document.getElementById("bulkCount");
    const selectAll = document.getElementById("selectAllCandidates");
    const viewTableBtn = document.getElementById("viewTableBtn");
    const viewCardsBtn = document.getElementById("viewCardsBtn");

    let viewMode = "table";
    let selectedIds = new Set();
    let currentCandidates = [];
    let debounceTimer = null;

    if (params.get("skill")) skillEl.value = params.get("skill");

    function buildQuery() {
      const [sort, order] = sortEl.value.split(":");
      const q = new URLSearchParams();
      if (searchEl.value.trim()) q.set("search", searchEl.value.trim());
      if (jobEl.value && jobEl.value !== "all") q.set("job_id", jobEl.value);
      if (statusEl.value && statusEl.value !== "all") q.set("status", statusEl.value);
      if (eduEl.value && eduEl.value !== "all") q.set("education", eduEl.value);
      if (Number(minScoreEl.value) > 0) q.set("min_score", minScoreEl.value);
      if (Number(minExpEl.value) > 0) q.set("min_exp", minExpEl.value);
      if (skillEl.value.trim()) q.set("skill", skillEl.value.trim());
      q.set("sort", sort);
      q.set("order", order);
      return q.toString();
    }

    function updateBulkBar() {
      bulkCount.textContent = selectedIds.size;
      bulkBar.classList.toggle("visible", selectedIds.size > 0);
    }

    function renderCandidates() {
      if (!currentCandidates.length) {
        const emptyHtml = `<div class="empty-state"><h4>No matching candidates</h4><p>Try lowering the minimum score or clearing filters.</p></div>`;
        tbody.innerHTML = `<tr><td colspan="8">${emptyHtml}</td></tr>`;
        cardsGrid.innerHTML = `<div class="card" style="grid-column:1/-1;">${emptyHtml}</div>`;
        return;
      }

      tbody.innerHTML = currentCandidates
        .map((c, idx) => {
          const checked = selectedIds.has(c.candidate_id) ? "checked" : "";
          const reqTotal = (c.matched_required || []).length + (c.missing_required || []).length;
          return `
            <tr>
              <td><input type="checkbox" class="cand-check" data-id="${esc(c.candidate_id)}" ${checked} /></td>
              <td>
                <a class="cand-cell-name" href="/candidates/${esc(c.candidate_id)}">
                  <span class="text-muted text-sm">#${idx + 1}</span>
                  <span>${esc(c.name)}</span>
                </a>
                <div class="cand-cell-sub">${esc(c.email || c.location || c.filename)}</div>
              </td>
              <td>
                <div class="text-sm fw-600">${esc(c.job_title)}</div>
                <div class="cand-cell-sub">${esc(c.fit_label)}</div>
              </td>
              <td><span class="score-pill ${scoreClass(c.overall_score)}">${c.overall_score}%</span></td>
              <td>
                <div class="text-sm fw-600">${(c.matched_required || []).length}/${reqTotal} req</div>
                <div class="cand-cell-sub">${c.scores.skills}% match</div>
              </td>
              <td>
                <div class="text-sm">${c.years_experience} yrs</div>
                <div class="cand-cell-sub">${esc(c.education_level)}</div>
              </td>
              <td>
                <select class="select status-inline-select" data-id="${esc(c.candidate_id)}" style="padding:4px 8px;font-size:12px;width:auto;">
                  ${["New", "Shortlisted", "Interview", "Offer", "Rejected"]
                    .map((st) => `<option value="${st}" ${st === c.status ? "selected" : ""}>${st}</option>`)
                    .join("")}
                </select>
              </td>
              <td>
                <a href="/candidates/${esc(c.candidate_id)}" class="btn btn-secondary btn-sm">Scorecard</a>
              </td>
            </tr>
          `;
        })
        .join("");

      cardsGrid.innerHTML = currentCandidates
        .map((c) => {
          const checked = selectedIds.has(c.candidate_id) ? "checked" : "";
          return `
            <article class="card cand-card">
              <div class="cand-card-top">
                <div>
                  <label class="flex items-center gap-2" style="cursor:pointer;color:var(--text);">
                    <input type="checkbox" class="cand-check" data-id="${esc(c.candidate_id)}" ${checked} />
                    <a href="/candidates/${esc(c.candidate_id)}" class="fw-700" style="font-size:15px;">${esc(c.name)}</a>
                  </label>
                  <div class="text-sm text-muted" style="margin-top:3px;">${esc(c.job_title)}</div>
                </div>
                ${renderScoreRing(c.overall_score, 56)}
              </div>
              <div class="flex items-center gap-2 flex-wrap">
                <span class="badge badge-${esc(c.status.toLowerCase())}">${esc(c.status)}</span>
                <span class="chip">${c.years_experience} yrs</span>
                <span class="chip">${esc(c.education_level)}</span>
              </div>
              <div class="chip-list">
                ${(c.matched_required || []).slice(0, 4).map((s) => `<span class="chip chip-match">&#10003; ${esc(s)}</span>`).join("")}
                ${(c.missing_required || []).slice(0, 2).map((s) => `<span class="chip chip-missing">&times; ${esc(s)}</span>`).join("")}
              </div>
              <div class="flex justify-between items-center" style="margin-top:auto;padding-top:6px;">
                <span class="text-sm text-muted">${esc(c.fit_label)}</span>
                <a href="/candidates/${esc(c.candidate_id)}" class="btn btn-primary btn-sm">View Scorecard</a>
              </div>
            </article>
          `;
        })
        .join("");

      document.querySelectorAll(".cand-check").forEach((chk) => {
        chk.addEventListener("change", () => {
          if (chk.checked) selectedIds.add(chk.dataset.id);
          else selectedIds.delete(chk.dataset.id);
          updateBulkBar();
        });
      });

      document.querySelectorAll(".status-inline-select").forEach((sel) => {
        sel.addEventListener("change", async () => {
          try {
            await api(`/api/candidates/${sel.dataset.id}`, {
              method: "PUT",
              body: { status: sel.value },
            });
            toast(`Status updated to ${sel.value} (SNS event logged).`, "success");
          } catch (err) {
            toast(err.message, "error");
            loadCandidates();
          }
        });
      });
    }

    async function loadCandidates() {
      try {
        const data = await api(`/api/candidates?${buildQuery()}`);
        currentCandidates = data.candidates || [];
        document.getElementById("candResultCount").textContent = data.count;
        document.getElementById("candTotalCount").textContent = data.total;
        const dl = document.getElementById("skillsDatalist");
        if (dl && data.available_skills) {
          dl.innerHTML = data.available_skills.map((s) => `<option value="${esc(s)}"></option>`).join("");
        }
        renderCandidates();
      } catch (err) {
        toast(err.message, "error");
      }
    }

    function scheduleLoad() {
      clearTimeout(debounceTimer);
      debounceTimer = setTimeout(loadCandidates, 200);
    }

    api("/api/jobs").then((d) => {
      const jobs = d.jobs || [];
      jobEl.innerHTML =
        `<option value="all">All Roles</option>` +
        jobs.map((j) => `<option value="${esc(j.job_id)}">${esc(j.title)}</option>`).join("");
      if (params.get("job_id")) jobEl.value = params.get("job_id");
      loadCandidates();
    });

    [jobEl, statusEl, eduEl, sortEl].forEach((el) => el.addEventListener("change", loadCandidates));
    searchEl.addEventListener("input", scheduleLoad);
    skillEl.addEventListener("input", scheduleLoad);
    minExpEl.addEventListener("input", scheduleLoad);
    minScoreEl.addEventListener("input", () => {
      minScoreVal.textContent = `${minScoreEl.value}%`;
      scheduleLoad();
    });

    document.getElementById("btnResetFilters").addEventListener("click", () => {
      searchEl.value = "";
      jobEl.value = "all";
      statusEl.value = "all";
      eduEl.value = "all";
      sortEl.value = "score:desc";
      minScoreEl.value = "0";
      minScoreVal.textContent = "0%";
      minExpEl.value = "0";
      skillEl.value = "";
      loadCandidates();
    });

    viewTableBtn.addEventListener("click", () => {
      viewMode = "table";
      viewTableBtn.classList.add("active");
      viewCardsBtn.classList.remove("active");
      tableCard.style.display = "block";
      cardsGrid.style.display = "none";
    });
    viewCardsBtn.addEventListener("click", () => {
      viewMode = "cards";
      viewCardsBtn.classList.add("active");
      viewTableBtn.classList.remove("active");
      tableCard.style.display = "none";
      cardsGrid.style.display = "grid";
    });

    selectAll.addEventListener("change", () => {
      if (selectAll.checked) currentCandidates.forEach((c) => selectedIds.add(c.candidate_id));
      else selectedIds.clear();
      renderCandidates();
      updateBulkBar();
    });

    document.querySelectorAll("[data-bulk]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const action = btn.dataset.bulk;
        const ids = Array.from(selectedIds);
        if (!ids.length) return;
        if (action === "delete" && !confirm(`Delete ${ids.length} selected candidate(s)?`)) return;
        try {
          const res = await api("/api/candidates/bulk", {
            method: "POST",
            body: { candidate_ids: ids, action },
          });
          toast(res.message, "success");
          selectedIds.clear();
          selectAll.checked = false;
          updateBulkBar();
          loadCandidates();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });

    document.getElementById("btnCompareSelected").addEventListener("click", () => {
      const ids = Array.from(selectedIds);
      if (ids.length < 2 || ids.length > 4) {
        toast("Select between 2 and 4 candidates to compare.", "error");
        return;
      }
      window.location.href = `/compare?ids=${encodeURIComponent(ids.join(","))}`;
    });

    document.getElementById("btnExportCsv").addEventListener("click", () => {
      window.location.href = `/api/candidates/export?${buildQuery()}`;
    });
  }

  // ==================== Page 5: Candidate Detail ====================

  function initCandidateDetailPage(candidateId) {
    const ringEl = document.getElementById("detailScoreRing");
    if (ringEl) {
      ringEl.innerHTML = renderScoreRing(ringEl.dataset.score, 98, "AI SCORE");
    }

    const notifsList = document.getElementById("candidateNotifsList");
    async function loadCandidateNotifs() {
      try {
        const data = await api(`/api/candidates/${candidateId}`);
        const notifs = data.notifications || [];
        notifsList.innerHTML = notifs.length
          ? notifs.map((n) => renderNotifItem(n)).join("")
          : `<div class="card-body text-muted text-sm">No alerts recorded for this candidate yet.</div>`;
      } catch (_err) {
        notifsList.innerHTML = `<div class="card-body text-muted text-sm">Unable to load alert history.</div>`;
      }
    }
    loadCandidateNotifs();

    // Pipeline status stepper
    const stepper = document.getElementById("statusStepper");
    const badge = document.getElementById("detailStatusBadge");
    if (stepper) {
      stepper.querySelectorAll(".step-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const newStatus = btn.dataset.status;
          const interviewDate = document.getElementById("interviewDateInput").value.trim();
          try {
            await api(`/api/candidates/${candidateId}`, {
              method: "PUT",
              body: { status: newStatus, interview_date: interviewDate },
            });
            stepper.querySelectorAll(".step-btn").forEach((b) => {
              b.className = "step-btn";
            });
            btn.classList.add(
              newStatus === "Rejected" ? "active-reject" : newStatus === "Offer" ? "active-offer" : "active"
            );
            badge.className = `badge badge-${newStatus.toLowerCase()}`;
            badge.textContent = newStatus;
            toast(`Candidate moved to ${newStatus} (SNS alert logged).`, "success");
            loadCandidateNotifs();
          } catch (err) {
            toast(err.message, "error");
          }
        });
      });
    }

    // Save interview date
    const saveDateBtn = document.getElementById("btnSaveInterviewDate");
    if (saveDateBtn) {
      saveDateBtn.addEventListener("click", async () => {
        const dateVal = document.getElementById("interviewDateInput").value.trim();
        try {
          await api(`/api/candidates/${candidateId}`, {
            method: "PUT",
            body: { interview_date: dateVal, notify: false },
          });
          toast("Interview date saved.", "success");
        } catch (err) {
          toast(err.message, "error");
        }
      });
    }

    // Delete candidate
    const delBtn = document.getElementById("btnDeleteCandidate");
    if (delBtn) {
      delBtn.addEventListener("click", async () => {
        if (!confirm("Permanently delete this candidate profile?")) return;
        try {
          await api(`/api/candidates/${candidateId}`, { method: "DELETE" });
          toast("Candidate deleted.", "success");
          setTimeout(() => (window.location.href = "/candidates"), 400);
        } catch (err) {
          toast(err.message, "error");
        }
      });
    }

    // Re-score / reassign
    const rescoreOut = document.getElementById("rescorePreviewOutput");
    async function runRescore(reassign) {
      const targetJobId = document.getElementById("rescoreJobSelect").value;
      try {
        const res = await api(`/api/candidates/${candidateId}/rescore`, {
          method: "POST",
          body: { job_id: targetJobId, reassign },
        });
        if (reassign) {
          toast(res.message, "success");
          setTimeout(() => window.location.reload(), 500);
          return;
        }
        const a = res.analysis;
        rescoreOut.style.display = "block";
        rescoreOut.innerHTML = `
          <div style="border:1px solid var(--border);border-radius:8px;padding:12px;background:#fafbfc;">
            <div class="flex items-center justify-between mb-3" style="margin-bottom:6px;">
              <strong class="text-sm">${esc(res.job_title)}</strong>
              <span class="score-pill ${scoreClass(a.scores.overall)}">${a.scores.overall}%</span>
            </div>
            <div class="text-sm text-muted mb-3" style="margin-bottom:6px;">${esc(a.summary)}</div>
            <div class="chip-list">
              ${(a.matched_required || []).map((s) => `<span class="chip chip-match">&#10003; ${esc(s)}</span>`).join("")}
              ${(a.missing_required || []).map((s) => `<span class="chip chip-missing">&times; ${esc(s)}</span>`).join("")}
            </div>
          </div>
        `;
      } catch (err) {
        toast(err.message, "error");
      }
    }
    document.getElementById("btnPreviewRescore").addEventListener("click", () => runRescore(false));
    document.getElementById("btnReassignRescore").addEventListener("click", () => {
      if (confirm("Re-assign this candidate to the selected job and overwrite scores?")) runRescore(true);
    });

    // Notes CRUD
    const noteForm = document.getElementById("noteForm");
    const notesList = document.getElementById("notesList");
    function renderNotes(notes) {
      if (!notes.length) {
        notesList.innerHTML = `<p class="text-muted text-sm" style="margin:0;">No recruiter notes added yet.</p>`;
        return;
      }
      notesList.innerHTML = notes
        .map(
          (n) => `
          <div style="border:1px solid var(--border);border-radius:8px;padding:10px 12px;margin-bottom:8px;background:#fafbfc;">
            <div class="flex items-center justify-between text-sm">
              <strong>${esc(n.author)}</strong>
              <button type="button" class="btn btn-ghost btn-sm btn-del-note" data-note-id="${esc(n.note_id)}" style="padding:2px 6px;">&times;</button>
            </div>
            <p style="margin:4px 0;font-size:13px;">${esc(n.text)}</p>
            <div class="text-muted" style="font-size:11px;">${esc(fmtDate(n.created_at))}</div>
          </div>
        `
        )
        .join("");
      bindDeleteNotes();
    }
    function bindDeleteNotes() {
      notesList.querySelectorAll(".btn-del-note").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            const res = await api(`/api/candidates/${candidateId}/notes/${btn.dataset.noteId}`, { method: "DELETE" });
            renderNotes(res.notes || []);
            toast("Note deleted.", "info");
          } catch (err) {
            toast(err.message, "error");
          }
        });
      });
    }
    bindDeleteNotes();

    noteForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const author = document.getElementById("noteAuthor").value.trim() || "Recruiter";
      const text = document.getElementById("noteText").value.trim();
      if (!text) return;
      try {
        const res = await api(`/api/candidates/${candidateId}/notes`, {
          method: "POST",
          body: { author, text },
        });
        document.getElementById("noteText").value = "";
        renderNotes(res.notes || []);
        toast("Note added.", "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  // ==================== Page 6: Side-by-Side Comparison ====================

  function initComparePage() {
    const jobSelect = document.getElementById("compareJobSelect");
    const selectorEl = document.getElementById("compareCandidateSelector");
    const resultsArea = document.getElementById("compareResultsArea");
    const params = new URLSearchParams(window.location.search);
    const preselected = new Set((params.get("ids") || "").split(",").filter(Boolean));
    let allCands = [];

    async function runComparison() {
      const ids = Array.from(selectorEl.querySelectorAll("input:checked")).map((i) => i.value);
      if (ids.length < 2 || ids.length > 4) {
        toast("Please select between 2 and 4 candidates to compare.", "error");
        return;
      }
      try {
        const data = await api("/api/compare", {
          method: "POST",
          body: { candidate_ids: ids, job_id: jobSelect.value },
        });
        const cands = data.candidates;
        resultsArea.style.display = "block";
        document.getElementById("compareRecommendation").textContent = data.recommendation;

        const metricRows = [
          { label: "Overall AI Score", key: "overall", suffix: "%" },
          { label: "Skills Match", key: "skills", suffix: "%" },
          { label: "Semantic / TF-IDF Fit", key: "semantic", suffix: "%" },
          { label: "Experience Fit", key: "experience", suffix: "%" },
          { label: "Education & Quality", key: "edu_quality", suffix: "%" },
          { label: "Years Experience", fn: (c) => c.years_experience, suffix: " yrs" },
          { label: "Matched Required Skills", fn: (c) => (c.matched_required || []).length, suffix: "" },
        ];

        const scoreTable = document.getElementById("compareScoreTable");
        scoreTable.innerHTML = `
          <thead>
            <tr>
              <th>Metric</th>
              ${cands
                .map(
                  (c) => `<th><a href="/candidates/${esc(c.candidate_id)}" style="color:var(--primary);">${esc(c.name)}</a><div class="cand-cell-sub" style="text-transform:none;">${esc(c.fit_label)}</div></th>`
                )
                .join("")}
            </tr>
          </thead>
          <tbody>
            ${metricRows
              .map((row) => {
                const vals = cands.map((c) => Number(row.fn ? row.fn(c) : (c.scores || {})[row.key] || 0));
                const maxVal = Math.max(...vals);
                return `
                  <tr>
                    <td class="fw-600">${esc(row.label)}</td>
                    ${vals
                      .map(
                        (v) =>
                          `<td class="${v === maxVal && maxVal > 0 ? "compare-winner" : ""}">${v}${esc(row.suffix)} ${v === maxVal && maxVal > 0 ? "★" : ""}</td>`
                      )
                      .join("")}
                  </tr>
                `;
              })
              .join("")}
            <tr>
              <td class="fw-600">Education Level</td>
              ${cands.map((c) => `<td>${esc(c.education_level)}</td>`).join("")}
            </tr>
            <tr>
              <td class="fw-600">Pipeline Status</td>
              ${cands.map((c) => `<td><span class="badge badge-${esc(c.status.toLowerCase())}">${esc(c.status)}</span></td>`).join("")}
            </tr>
          </tbody>
        `;

        const sharedEl = document.getElementById("compareSharedSkills");
        sharedEl.innerHTML = (data.shared_skills || []).length
          ? data.shared_skills.map((s) => `<span class="chip chip-match">&#10003; ${esc(s)}</span>`).join("")
          : `<span class="text-muted text-sm">No overlapping skills across all selected candidates.</span>`;

        const skillsTable = document.getElementById("compareSkillsTable");
        skillsTable.innerHTML = `
          <thead>
            <tr>
              <th>Skill</th>
              ${cands.map((c) => `<th>${esc(c.name)}</th>`).join("")}
            </tr>
          </thead>
          <tbody>
            ${(data.all_skills || [])
              .slice(0, 30)
              .map((sk) => {
                return `
                  <tr>
                    <td class="fw-600">${esc(sk)}</td>
                    ${cands
                      .map((c) => {
                        const has = (c.skills || []).includes(sk);
                        return has ? `<td class="matrix-yes">&#10003; Yes</td>` : `<td class="matrix-no">—</td>`;
                      })
                      .join("")}
                  </tr>
                `;
              })
              .join("")}
          </tbody>
        `;
      } catch (err) {
        toast(err.message, "error");
      }
    }

    document.getElementById("btnRunCompare").addEventListener("click", runComparison);

    Promise.all([api("/api/jobs"), api("/api/candidates?sort=score&order=desc")])
      .then(([jobsData, candsData]) => {
        const jobs = jobsData.jobs || [];
        allCands = candsData.candidates || [];
        jobSelect.innerHTML =
          `<option value="">Use each candidate's assigned role</option>` +
          jobs.map((j) => `<option value="${esc(j.job_id)}">${esc(j.title)}</option>`).join("");

        selectorEl.innerHTML = allCands
          .map((c) => {
            const checked = preselected.has(c.candidate_id) ? "checked" : "";
            return `
              <label style="border:1px solid var(--border);border-radius:8px;padding:10px 12px;display:flex;align-items:center;justify-content:space-between;gap:8px;cursor:pointer;background:#fff;">
                <span class="flex items-center gap-2" style="min-width:0;">
                  <input type="checkbox" value="${esc(c.candidate_id)}" ${checked} />
                  <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
                    <strong>${esc(c.name)}</strong><br />
                    <span class="text-muted" style="font-size:11.5px;">${esc(c.job_title)}</span>
                  </span>
                </span>
                <span class="score-pill ${scoreClass(c.overall_score)}">${c.overall_score}%</span>
              </label>
            `;
          })
          .join("");

        if (preselected.size >= 2 && preselected.size <= 4) runComparison();
      })
      .catch((err) => toast(err.message, "error"));
  }

  // ==================== Page 7: Notifications & AWS Status ====================

  function initNotificationsPage() {
    const banner = document.getElementById("awsModeBanner");
    const details = document.getElementById("awsStatusDetails");
    const logList = document.getElementById("notificationsLogList");
    const filterType = document.getElementById("notifFilterType");
    const filterStatus = document.getElementById("notifFilterStatus");

    async function loadAwsStatus() {
      try {
        const s = await api("/api/aws/status");
        const isAws = s.active_mode === "aws";
        banner.className = `alert-banner ${isAws ? "success" : "warn"}`;
        banner.innerHTML = `<strong>${isAws ? "AWS Production Mode Active:" : "Local Demo Mode Active:"}</strong> ${esc(s.reason)}`;

        const tblRows = Object.entries(s.tables || {})
          .filter(([k]) => k !== "candidates_gsi")
          .map(([key, name]) => {
            const st = (s.table_statuses || {})[name] || (isAws ? "CONNECTED" : "SIMULATED (JSON)");
            const cls = isAws ? "badge-sent" : "badge-simulated";
            return `<tr><td class="fw-600">${esc(key.toUpperCase())}</td><td><code>${esc(name)}</code></td><td><span class="badge ${cls}">${esc(st)}</span></td></tr>`;
          })
          .join("");

        details.innerHTML = `
          <div class="text-sm mb-3" style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
            <div><span class="text-muted">Region:</span> <strong>${esc(s.region)}</strong></div>
            <div><span class="text-muted">Storage:</span> <strong>${esc(s.storage_location)}</strong></div>
            <div><span class="text-muted">Boto3 SDK:</span> <strong>${s.boto3_installed ? "Installed" : "Missing"}</strong></div>
            <div><span class="text-muted">Parsers:</span> <strong>PDF:${s.parsers.pdf ? "OK" : "No"} / DOCX:${s.parsers.docx ? "OK" : "No"}</strong></div>
          </div>
          <div class="text-sm mb-3">
            <span class="text-muted">SNS Topic ARN:</span>
            <code>${esc(s.sns_topic_arn || "Not set (local simulation active)")}</code>
          </div>
          ${
            s.iam_identity
              ? `<div class="text-sm mb-3"><span class="text-muted">IAM Role / Caller:</span> <code>${esc(s.iam_identity.arn)}</code></div>`
              : `<div class="text-sm text-muted mb-3">IAM Identity: Uses EC2 Instance Profile / default Boto3 credential chain when deployed on AWS.</div>`
          }
          <div class="table-wrap">
            <table>
              <thead><tr><th>Entity</th><th>DynamoDB Table Name</th><th>Status</th></tr></thead>
              <tbody>${tblRows}</tbody>
            </table>
          </div>
        `;

        if (s.settings) {
          document.getElementById("settingThreshold").value = s.settings.high_match_threshold ?? 78;
          document.getElementById("settingRecipient").value = s.settings.notification_recipient || "";
          document.getElementById("settingAutoEnabled").checked = s.settings.auto_alert_enabled !== false;
        }
      } catch (err) {
        toast(err.message, "error");
      }
    }

    async function loadNotifications() {
      try {
        const q = new URLSearchParams();
        if (filterType.value !== "all") q.set("event_type", filterType.value);
        if (filterStatus.value !== "all") q.set("status", filterStatus.value);
        const data = await api(`/api/notifications?${q.toString()}`);
        const items = data.notifications || [];
        if (!items.length) {
          logList.innerHTML = `<div class="card-body text-muted text-sm">No notification events match the selected filter.</div>`;
          return;
        }
        logList.innerHTML = items.map((n) => renderNotifItem(n, true)).join("");
        logList.querySelectorAll(".btn-del-notif").forEach((btn) => {
          btn.addEventListener("click", async () => {
            try {
              await api(`/api/notifications/${btn.dataset.id}`, { method: "DELETE" });
              toast("Notification removed.", "info");
              loadNotifications();
            } catch (err) {
              toast(err.message, "error");
            }
          });
        });
      } catch (err) {
        toast(err.message, "error");
      }
    }

    document.getElementById("settingsForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/settings", {
          method: "PUT",
          body: {
            high_match_threshold: Number(document.getElementById("settingThreshold").value || 78),
            notification_recipient: document.getElementById("settingRecipient").value.trim(),
            auto_alert_enabled: document.getElementById("settingAutoEnabled").checked,
          },
        });
        toast(res.message || "Settings saved.", "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    document.getElementById("testNotifForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = document.getElementById("btnSendTestNotif");
      btn.disabled = true;
      try {
        const res = await api("/api/notifications/test", {
          method: "POST",
          body: {
            subject: document.getElementById("testNotifSubject").value.trim(),
            message: document.getElementById("testNotifMessage").value.trim(),
          },
        });
        toast(`Test alert ${res.notification.status} (${res.notification.delivery_mode}).`, "success");
        loadNotifications();
      } catch (err) {
        toast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });

    filterType.addEventListener("change", loadNotifications);
    filterStatus.addEventListener("change", loadNotifications);

    loadAwsStatus();
    loadNotifications();
  }

  // ==================== Bootstrap ====================

  document.addEventListener("DOMContentLoaded", initSidebar);

  window.ResumeAnalyzer = {
    initDashboard,
    initJobsPage,
    initAnalyzePage,
    initCandidatesPage,
    initCandidateDetailPage,
    initComparePage,
    initNotificationsPage,
  };
})();
