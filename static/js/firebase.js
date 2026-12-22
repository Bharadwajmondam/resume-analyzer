/**
 * Firebase Web SDK v10 ES Module Initializer (CDN-based for Flask / Vanilla JS)
 * -----------------------------------------------------------------------------
 * Loads the real public Firebase config dynamically from GET /api/firebase-config
 * (backed by .env VITE_FIREBASE_* variables). Zero credentials are hardcoded.
 */

import { initializeApp, getApps } from "https://www.gstatic.com/firebasejs/10.14.1/firebase-app.js";
import {
  getAuth,
  setPersistence,
  browserLocalPersistence,
  GoogleAuthProvider,
} from "https://www.gstatic.com/firebasejs/10.14.1/firebase-auth.js";
import { getFirestore } from "https://www.gstatic.com/firebasejs/10.14.1/firebase-firestore.js";

let _initPromise = null;

export async function initFirebase() {
  if (_initPromise) return _initPromise;

  _initPromise = (async () => {
    const resp = await fetch("/api/firebase-config", { cache: "no-store" });
    if (!resp.ok) {
      return {
        configured: false,
        missingKeys: ["API endpoint unavailable"],
        app: null,
        auth: null,
        db: null,
        googleProvider: null,
      };
    }

    const data = await resp.json();
    if (!data.configured || !data.config) {
      return {
        configured: false,
        missingKeys: data.missing_keys || [],
        app: null,
        auth: null,
        db: null,
        googleProvider: null,
      };
    }

    const app = getApps().length ? getApps()[0] : initializeApp(data.config);
    const auth = getAuth(app);
    // Firebase Auth persistence keeps users logged in across browser refreshes
    await setPersistence(auth, browserLocalPersistence);
    const db = getFirestore(app);
    const googleProvider = new GoogleAuthProvider();
    googleProvider.setCustomParameters({ prompt: "select_account" });

    return {
      configured: true,
      missingKeys: [],
      app,
      auth,
      db,
      googleProvider,
    };
  })();

  return _initPromise;
}
