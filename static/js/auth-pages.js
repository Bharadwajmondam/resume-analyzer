/**
 * Page Controllers for /login, /signup, /dashboard, and Topbar Auth Controls
 */

import {
  watchAuth,
  registerWithEmail,
  loginWithEmail,
  loginWithGoogle,
  resetPassword,
  logoutUser,
  fetchUserProfile,
  updateUserProfileFields,
  listSavedItems,
  addSavedItem,
  toggleSavedItem,
  deleteSavedItem,
  mapFirebaseError,
} from "./auth.js";

function esc(val) {
  if (val === null || val === undefined) return "";
  return String(val)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function showAlert(el, message, type = "error") {
  if (!el) return;
  el.textContent = message;
  el.className = `auth-alert show ${type}`;
}

function clearAlert(el) {
  if (!el) return;
  el.className = "auth-alert";
  el.textContent = "";
}

function showConfigWarning(el, fb) {
  if (!fb.configured && el) {
    const keys = (fb.missingKeys || []).join(", ");
    showAlert(
      el,
      `Firebase is not configured yet. Add these real project values to .env and restart the server: ${keys}.`,
      "warn"
    );
  }
}

function bindPasswordToggles() {
  document.querySelectorAll(".pw-toggle").forEach((btn) => {
    btn?.addEventListener("click", () => {
      const target = document.getElementById(btn.dataset.target);
      if (!target) return;
      const show = target.type === "password";
      target.type = show ? "text" : "password";
      btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
      btn.innerHTML = show
        ? `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94"/><path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19"/><line x1="1" y1="1" x2="23" y2="23"/></svg>`
        : `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>`;
    });
  });
}

function setLoading(btn, loading, loadingText = "Please wait...") {
  if (!btn) return;
  if (loading) {
    btn.dataset.origHtml = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `<span class="spinner"></span><span>${esc(loadingText)}</span>`;
  } else {
    btn.disabled = false;
    if (btn.dataset.origHtml) btn.innerHTML = btn.dataset.origHtml;
  }
}

function fmtFirestoreTimestamp(ts) {
  if (!ts) return "Just now";
  if (typeof ts.toDate === "function") return ts.toDate().toLocaleString();
  if (ts.seconds) return new Date(ts.seconds * 1000).toLocaleString();
  return String(ts);
}

function initialsFrom(name, email) {
  const src = (name || email || "U").trim();
  const parts = src.split(/\s+/);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return src.slice(0, 2).toUpperCase();
}

// ==================== /login Page ====================

export async function initLoginPage() {
  bindPasswordToggles();
  const alertEl = document.getElementById("loginAlert");
  const form = document.getElementById("loginForm");
  const btnLogin = document.getElementById("btnLoginSubmit");
  const btnGoogle = document.getElementById("btnGoogleLogin");
  const btnForgotToggle = document.getElementById("btnForgotToggle");
  const forgotPanel = document.getElementById("forgotPanel");
  const btnCancelForgot = document.getElementById("btnCancelForgot");
  const forgotForm = document.getElementById("forgotForm");
  const btnResetSubmit = document.getElementById("btnResetSubmit");
  const params = new URLSearchParams(window.location.search);
  const rawNext = params.get("next") || "";
  const nextUrl = rawNext.startsWith("/") && !rawNext.startsWith("//") ? rawNext : "/";

  // Preserve ?next=... when switching to Sign Up
  const signupLink = document.querySelector('a[href*="/signup"]');
  if (signupLink && rawNext.startsWith("/") && !rawNext.startsWith("//")) {
    signupLink.href = `/signup?next=${encodeURIComponent(nextUrl)}`;
  }

  // Redirect already authenticated users straight to their destination
  await watchAuth((user, fb) => {
    if (user) {
      window.location.replace(nextUrl);
      return;
    }
    showConfigWarning(alertEl, fb);
  });

  btnForgotToggle?.addEventListener("click", () => {
    clearAlert(alertEl);
    form.style.display = "none";
    forgotPanel.style.display = "block";
    document.getElementById("resetEmail").value = document.getElementById("loginEmail").value.trim();
  });

  btnCancelForgot?.addEventListener("click", () => {
    clearAlert(alertEl);
    forgotPanel.style.display = "none";
    form.style.display = "block";
  });

  form?.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAlert(alertEl);
    const email = document.getElementById("loginEmail").value.trim();
    const password = document.getElementById("loginPassword").value;

    if (!email || !password) {
      showAlert(alertEl, "Please enter both your email and password.");
      return;
    }

    setLoading(btnLogin, true, "Signing in...");
    try {
      await loginWithEmail({ email, password });
      showAlert(alertEl, "Signed in successfully! Redirecting to dashboard...", "success");
      window.location.replace(nextUrl);
    } catch (err) {
      showAlert(alertEl, mapFirebaseError(err), "error");
    } finally {
      setLoading(btnLogin, false);
    }
  });

  forgotForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAlert(alertEl);
    const email = document.getElementById("resetEmail").value.trim();
    if (!email) {
      showAlert(alertEl, "Please enter your account email address.");
      return;
    }
    setLoading(btnResetSubmit, true, "Sending reset link...");
    try {
      await resetPassword(email);
      showAlert(
        alertEl,
        `Password reset email sent to ${email}. Check your inbox (and spam folder).`,
        "success"
      );
      forgotPanel.style.display = "none";
      form.style.display = "block";
    } catch (err) {
      showAlert(alertEl, mapFirebaseError(err), "error");
    } finally {
      setLoading(btnResetSubmit, false);
    }
  });

  btnGoogle?.addEventListener("click", async () => {
    clearAlert(alertEl);
    btnGoogle.disabled = true;
    try {
      await loginWithGoogle();
      showAlert(alertEl, "Google sign-in successful! Redirecting...", "success");
      window.location.replace(nextUrl);
    } catch (err) {
      showAlert(alertEl, mapFirebaseError(err), "error");
    } finally {
      btnGoogle.disabled = false;
    }
  });
}

// ==================== /signup Page ====================

export async function initSignupPage() {
  bindPasswordToggles();
  const alertEl = document.getElementById("signupAlert");
  const form = document.getElementById("signupForm");
  const btnSignup = document.getElementById("btnSignupSubmit");
  const btnGoogle = document.getElementById("btnGoogleSignup");
  const pwInput = document.getElementById("signupPassword");
  const strengthBar = document.getElementById("pwStrengthBar");
  const params = new URLSearchParams(window.location.search);
  const rawNext = params.get("next") || "";
  const nextUrl = rawNext.startsWith("/") && !rawNext.startsWith("//") ? rawNext : "/";

  // Preserve ?next=... when switching to Login
  const loginLink = document.querySelector('a[href*="/login"]');
  if (loginLink && rawNext.startsWith("/") && !rawNext.startsWith("//")) {
    loginLink.href = `/login?next=${encodeURIComponent(nextUrl)}`;
  }

  // Redirect already authenticated users straight to their destination
  await watchAuth((user, fb) => {
    if (user) {
      window.location.replace(nextUrl);
      return;
    }
    showConfigWarning(alertEl, fb);
  });

  pwInput?.addEventListener("input", () => {
    const val = pwInput.value;
    let score = 0;
    if (val.length >= 6) score += 25;
    if (val.length >= 10) score += 25;
    if (/[A-Z]/.test(val) && /[a-z]/.test(val)) score += 20;
    if (/\d/.test(val)) score += 15;
    if (/[^A-Za-z0-9]/.test(val)) score += 15;
    strengthBar.style.width = `${score}%`;
    strengthBar.style.background = score >= 75 ? "#10b981" : score >= 45 ? "#f59e0b" : "#ef4444";
  });

  form?.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAlert(alertEl);
    const fullName = document.getElementById("signupName").value.trim();
    const email = document.getElementById("signupEmail").value.trim();
    const password = pwInput.value;
    const confirmPassword = document.getElementById("signupConfirm").value;

    if (fullName.length < 2) {
      showAlert(alertEl, "Please enter your full name (at least 2 characters).");
      return;
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      showAlert(alertEl, "Please enter a valid email address.");
      return;
    }
    if (password.length < 6) {
      showAlert(alertEl, "Password must be at least 6 characters long.");
      return;
    }
    if (password !== confirmPassword) {
      showAlert(alertEl, "Passwords do not match. Please re-enter them.");
      return;
    }

    setLoading(btnSignup, true, "Creating account...");
    try {
      await registerWithEmail({ fullName, email, password });
      showAlert(alertEl, "Account created! Redirecting...", "success");
      window.location.replace(nextUrl);
    } catch (err) {
      showAlert(alertEl, mapFirebaseError(err), "error");
    } finally {
      setLoading(btnSignup, false);
    }
  });

  btnGoogle?.addEventListener("click", async () => {
    clearAlert(alertEl);
    btnGoogle.disabled = true;
    try {
      await loginWithGoogle();
      showAlert(alertEl, "Signed in with Google! Redirecting...", "success");
      window.location.replace(nextUrl);
    } catch (err) {
      showAlert(alertEl, mapFirebaseError(err), "error");
    } finally {
      btnGoogle.disabled = false;
    }
  });
}

// ==================== /dashboard Protected User Page ====================

export async function initUserDashboardPage() {
  const guardEl = document.getElementById("authGuardLoader");
  const contentEl = document.getElementById("protectedDashboardContent");
  const alertEl = document.getElementById("dashboardAlert");
  const itemsListEl = document.getElementById("firestoreItemsList");
  const itemForm = document.getElementById("firestoreItemForm");
  const profileForm = document.getElementById("profileUpdateForm");
  const btnLogout = document.getElementById("btnDashboardLogout");

  let activeUser = null;

  async function refreshSavedItems() {
    if (!activeUser) return;
    try {
      const items = await listSavedItems(activeUser.uid);
      if (!items.length) {
        itemsListEl.innerHTML = `<div class="text-muted text-sm" style="padding:12px 0;">No personal recruiting notes saved yet. Add one above to store it in Cloud Firestore under <code>users/${esc(activeUser.uid)}/saved_items</code>.</div>`;
        return;
      }
      itemsListEl.innerHTML = items
        .map(
          (item) => `
          <div class="fs-item-row ${item.completed ? "done" : ""}" data-id="${esc(item.id)}">
            <label class="flex items-center gap-2" style="cursor:pointer;min-width:0;flex:1;">
              <input type="checkbox" class="fs-toggle" data-id="${esc(item.id)}" ${item.completed ? "checked" : ""} />
              <span style="min-width:0;">
                <span class="fs-item-text fw-600">${esc(item.title)}</span>
                <span class="chip" style="margin-left:8px;font-size:11px;">${esc(item.category || "Note")}</span>
              </span>
            </label>
            <button type="button" class="btn btn-ghost btn-sm fs-delete" data-id="${esc(item.id)}" title="Delete">&times;</button>
          </div>
        `
        )
        .join("");

      itemsListEl.querySelectorAll(".fs-toggle").forEach((chk) => {
        chk?.addEventListener("change", async () => {
          try {
            await toggleSavedItem(activeUser.uid, chk.dataset.id, chk.checked);
            refreshSavedItems();
          } catch (err) {
            showAlert(alertEl, mapFirebaseError(err), "error");
          }
        });
      });

      itemsListEl.querySelectorAll(".fs-delete").forEach((btn) => {
        btn?.addEventListener("click", async () => {
          try {
            await deleteSavedItem(activeUser.uid, btn.dataset.id);
            refreshSavedItems();
          } catch (err) {
            showAlert(alertEl, mapFirebaseError(err), "error");
          }
        });
      });
    } catch (err) {
      showAlert(alertEl, mapFirebaseError(err), "error");
    }
  }

  await watchAuth(async (user, fb) => {
    if (!fb.configured) {
      guardEl.innerHTML = `
        <div class="card" style="max-width:560px;text-align:center;padding:28px;">
          <h3 class="card-title" style="margin-bottom:8px;">Firebase Configuration Required</h3>
          <p class="text-muted text-sm" style="margin:0 0 16px;">
            The protected dashboard requires a real Firebase project. Add <code>${esc((fb.missingKeys || []).join(", "))}</code> to your <code>.env</code> file and restart Flask.
          </p>
          <a href="/login" class="btn btn-primary btn-sm">Go to Login Setup</a>
        </div>
      `;
      return;
    }

    if (!user) {
      window.location.replace("/login?next=/dashboard");
      return;
    }

    activeUser = user;
    guardEl.style.display = "none";
    contentEl.style.display = "block";

    // Populate user identity immediately
    const displayName = user.displayName || "Authenticated User";
    document.getElementById("profileName").textContent = displayName;
    document.getElementById("profileEmail").textContent = user.email || "";
    document.getElementById("profileUid").textContent = user.uid;
    document.getElementById("profilePathLabel").textContent = `users/${user.uid}`;
    document.getElementById("editDisplayName").value = displayName;

    const avatarEl = document.getElementById("profileAvatarContainer");
    if (user.photoURL) {
      avatarEl.innerHTML = `<img src="${esc(user.photoURL)}" alt="${esc(displayName)}" class="profile-avatar-lg" referrerpolicy="no-referrer" />`;
    } else {
      avatarEl.innerHTML = `<div class="profile-avatar-lg">${esc(initialsFrom(displayName, user.email))}</div>`;
    }

    // Retrieve user profile document from Cloud Firestore
    try {
      const profile = await fetchUserProfile(user.uid);
      if (profile) {
        if (profile.displayName) {
          document.getElementById("profileName").textContent = profile.displayName;
          document.getElementById("editDisplayName").value = profile.displayName;
        }
        document.getElementById("profileProvider").textContent =
          profile.provider === "google" ? "Google OAuth" : "Email / Password";
        document.getElementById("profileCreatedAt").textContent = fmtFirestoreTimestamp(profile.createdAt);
        document.getElementById("profileLastLogin").textContent = fmtFirestoreTimestamp(profile.lastLoginAt);
        document.getElementById("editDepartment").value = profile.department || "";
        document.getElementById("editRoleTitle").value = profile.roleTitle || "";
      }
    } catch (err) {
      showAlert(alertEl, mapFirebaseError(err), "error");
    }

    await refreshSavedItems();
  });

  if (btnLogout) {
    btnLogout?.addEventListener("click", async () => {
      try {
        await logoutUser();
        window.location.replace("/login");
      } catch (err) {
        showAlert(alertEl, mapFirebaseError(err), "error");
      }
    });
  }

  if (profileForm) {
    profileForm?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!activeUser) return;
      clearAlert(alertEl);
      const displayName = document.getElementById("editDisplayName").value.trim();
      const department = document.getElementById("editDepartment").value.trim();
      const roleTitle = document.getElementById("editRoleTitle").value.trim();
      if (displayName.length < 2) {
        showAlert(alertEl, "Display name must be at least 2 characters.");
        return;
      }
      try {
        await updateUserProfileFields(activeUser.uid, { displayName, department, roleTitle });
        document.getElementById("profileName").textContent = displayName;
        showAlert(alertEl, "Profile saved to Cloud Firestore!", "success");
      } catch (err) {
        showAlert(alertEl, mapFirebaseError(err), "error");
      }
    });
  }

  if (itemForm) {
    itemForm?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!activeUser) return;
      clearAlert(alertEl);
      const titleInput = document.getElementById("fsItemTitle");
      const catSelect = document.getElementById("fsItemCategory");
      const title = titleInput.value.trim();
      if (!title) return;
      try {
        await addSavedItem(activeUser.uid, title, catSelect.value);
        titleInput.value = "";
        showAlert(alertEl, "Saved to Cloud Firestore (synced across your devices).", "success");
        await refreshSavedItems();
      } catch (err) {
        showAlert(alertEl, mapFirebaseError(err), "error");
      }
    });
  }
}

// ==================== Topbar Auth Controls & Auth Gate ====================

const PROTECTED_PATHS = [
  "/",
  "/analyze",
  "/candidates",
  "/jobs",
  "/compare",
  "/notifications",
  "/dashboard",
];

function isProtectedPath(pathname) {
  return PROTECTED_PATHS.some((p) => pathname === p || (p !== "/" && pathname.startsWith(p + "/")));
}

function revealAppShell() {
  const shell = document.querySelector(".app-shell");
  if (shell) shell.style.visibility = "visible";
  const loader = document.getElementById("globalAuthCheck");
  if (loader) loader.remove();
}

export async function initTopbarAuth() {
  const container = document.getElementById("topbarAuthSlot");
  let currentUser = null;

  // Gate all interactive buttons and links when user is not logged in
  document.addEventListener(
    "click",
    (e) => {
      if (currentUser) return; // Authenticated: allow everything normally

      const target = e.target.closest("a, button, [role='button']");
      if (!target) return;

      // Allow mobile sidebar toggle & backdrop
      if (target.id === "menuToggle" || target.id === "sidebarBackdrop") return;

      // Allow Login / Sign Up buttons in topbar
      if (target.closest("#topbarAuthSlot")) return;

      const href = target.tagName === "A" ? target.getAttribute("href") || "" : "";
      if (href === "/login" || href === "/signup" || href.startsWith("/login?") || href.startsWith("/signup?")) {
        return;
      }

      // Allow clicking brand logo to stay on /
      if (target.classList.contains("sidebar-brand") && window.location.pathname === "/") {
        return;
      }

      e.preventDefault();
      e.stopPropagation();

      let nextTarget = window.location.pathname + window.location.search;
      if (href && href.startsWith("/") && !href.startsWith("//") && href !== "/") {
        nextTarget = href;
      } else if (nextTarget === "/") {
        nextTarget = "/";
      }

      window.location.href = `/login?next=${encodeURIComponent(nextTarget)}`;
    },
    true
  );

  await watchAuth((user, fb) => {
    currentUser = user;

    // If visiting any protected route (including "/") while logged out, redirect straight to /login
    if (!user && fb && fb.configured && isProtectedPath(window.location.pathname)) {
      const nextTarget = window.location.pathname + window.location.search;
      const loginUrl =
        nextTarget === "/" ? "/login" : `/login?next=${encodeURIComponent(nextTarget)}`;
      window.location.replace(loginUrl);
      return;
    }

    revealAppShell();

    if (!container) return;

    if (!user) {
      container.innerHTML = `
        <a href="/login" class="btn btn-secondary btn-sm">Login</a>
        <a href="/signup" class="btn btn-primary btn-sm">Sign Up</a>
      `;
      return;
    }

    const label = user.displayName || user.email || "Account";
    const avatar = user.photoURL
      ? `<img src="${esc(user.photoURL)}" alt="" class="topbar-user-avatar" referrerpolicy="no-referrer" />`
      : `<span class="topbar-user-avatar">${esc(initialsFrom(user.displayName, user.email))}</span>`;

    container.innerHTML = `
      <a href="/dashboard" class="topbar-user-pill" title="Open My Account Dashboard">
        ${avatar}
        <span>${esc(label.split(" ")[0])}</span>
      </a>
      <button type="button" class="btn btn-ghost btn-sm" id="topbarLogoutBtn">Logout</button>
    `;

    const logoutHandler = async () => {
      try {
        await logoutUser();
        window.location.href = "/login";
      } catch (_err) {
        window.location.href = "/login";
      }
    };

    const logoutBtn = document.getElementById("topbarLogoutBtn");
    if (logoutBtn) logoutBtn.addEventListener("click", logoutHandler);

    const sidebarLogoutBtn = document.getElementById("sidebarLogoutBtn");
    if (sidebarLogoutBtn && !sidebarLogoutBtn.dataset.bound) {
      sidebarLogoutBtn.dataset.bound = "1";
      sidebarLogoutBtn.addEventListener("click", logoutHandler);
    }
  });
}
