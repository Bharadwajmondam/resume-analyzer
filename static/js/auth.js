/**
 * Real Google Firebase Authentication & Cloud Firestore Service Layer
 * -------------------------------------------------------------------
 * No mock users, no fake logins, no hardcoded credentials, no localStorage auth.
 */

import { initFirebase } from "./firebase.js";
import {
  createUserWithEmailAndPassword,
  signInWithEmailAndPassword,
  signInWithPopup,
  signOut,
  updateProfile,
  sendPasswordResetEmail,
  onAuthStateChanged,
} from "https://www.gstatic.com/firebasejs/10.14.1/firebase-auth.js";
import {
  doc,
  getDoc,
  setDoc,
  updateDoc,
  deleteDoc,
  collection,
  addDoc,
  getDocs,
  query,
  orderBy,
  serverTimestamp,
} from "https://www.gstatic.com/firebasejs/10.14.1/firebase-firestore.js";

export function mapFirebaseError(err) {
  const code = (err && err.code) || "";
  const map = {
    "auth/invalid-email": "Please enter a valid email address.",
    "auth/wrong-password": "Incorrect password. Please try again or reset it.",
    "auth/invalid-credential": "Invalid email or password. Please check your credentials.",
    "auth/user-not-found": "No account found with this email address.",
    "auth/email-already-in-use": "This email is already registered. Please log in instead.",
    "auth/weak-password": "Password is too weak. Use at least 6 characters (mix letters & numbers).",
    "auth/network-request-failed": "Network error. Please check your internet connection and retry.",
    "auth/too-many-requests": "Too many failed attempts. Please wait a moment and try again.",
    "auth/popup-closed-by-user": "Google sign-in popup was closed before completing.",
    "auth/cancelled-popup-request": "Sign-in popup request was cancelled.",
    "auth/popup-blocked": "Popup blocked by browser. Please allow popups for this site.",
    "auth/unauthorized-domain": "This domain is not authorized in Firebase Auth settings (add 127.0.0.1 / localhost).",
    "auth/operation-not-allowed": "This sign-in method is disabled in Firebase Console -> Authentication -> Sign-in method.",
    "auth/user-disabled": "This account has been disabled by an administrator.",
    "permission-denied": "Firestore permission denied. Verify firestore.rules is deployed for your project.",
  };
  if (map[code]) return map[code];
  return (err && err.message) || "Authentication failed. Please try again.";
}

async function ensureConfigured() {
  const fb = await initFirebase();
  if (!fb.configured) {
    throw new Error(
      `Firebase is not configured yet. Add ${fb.missingKeys.join(", ")} to your .env file and restart the server.`
    );
  }
  return fb;
}

export async function getFirebaseStatus() {
  return initFirebase();
}

export async function watchAuth(callback) {
  const fb = await initFirebase();
  if (!fb.configured) {
    callback(null, fb);
    return () => {};
  }
  return onAuthStateChanged(fb.auth, (user) => callback(user, fb));
}

export async function registerWithEmail({ fullName, email, password }) {
  const fb = await ensureConfigured();
  const credential = await createUserWithEmailAndPassword(fb.auth, email, password);
  const user = credential.user;

  await updateProfile(user, { displayName: fullName });

  // Automatically create users/{uid} document in Cloud Firestore
  const userRef = doc(fb.db, "users", user.uid);
  await setDoc(
    userRef,
    {
      uid: user.uid,
      email: user.email || email,
      displayName: fullName,
      photoURL: user.photoURL || "",
      provider: "password",
      createdAt: serverTimestamp(),
      lastLoginAt: serverTimestamp(),
    },
    { merge: true }
  );

  return user;
}

export async function loginWithEmail({ email, password }) {
  const fb = await ensureConfigured();
  const credential = await signInWithEmailAndPassword(fb.auth, email, password);
  const user = credential.user;

  // Merge lastLoginAt without overwriting existing profile fields
  const userRef = doc(fb.db, "users", user.uid);
  await setDoc(
    userRef,
    {
      uid: user.uid,
      email: user.email || email,
      lastLoginAt: serverTimestamp(),
    },
    { merge: true }
  );

  return user;
}

export async function loginWithGoogle() {
  const fb = await ensureConfigured();
  const result = await signInWithPopup(fb.auth, fb.googleProvider);
  const user = result.user;

  const userRef = doc(fb.db, "users", user.uid);
  const existing = await getDoc(userRef);

  const profilePayload = {
    uid: user.uid,
    email: user.email || "",
    displayName: user.displayName || (existing.exists() ? existing.data().displayName : "Google User"),
    photoURL: user.photoURL || "",
    provider: "google",
    lastLoginAt: serverTimestamp(),
  };

  // Only set createdAt when creating the document for the first time
  if (!existing.exists()) {
    profilePayload.createdAt = serverTimestamp();
  }

  // Merge ensures any existing user fields (department, roleTitle, etc.) are never overwritten
  await setDoc(userRef, profilePayload, { merge: true });
  return user;
}

export async function resetPassword(email) {
  const fb = await ensureConfigured();
  await sendPasswordResetEmail(fb.auth, email);
}

export async function logoutUser() {
  const fb = await ensureConfigured();
  await signOut(fb.auth);
}

export async function fetchUserProfile(uid) {
  const fb = await ensureConfigured();
  const snap = await getDoc(doc(fb.db, "users", uid));
  return snap.exists() ? snap.data() : null;
}

export async function updateUserProfileFields(uid, fields) {
  const fb = await ensureConfigured();
  const userRef = doc(fb.db, "users", uid);
  await setDoc(
    userRef,
    {
      uid,
      ...fields,
      updatedAt: serverTimestamp(),
    },
    { merge: true }
  );
  if (fields.displayName && fb.auth.currentUser) {
    await updateProfile(fb.auth.currentUser, { displayName: fields.displayName });
  }
}

// ==================== User-Specific Cloud Firestore Collection ====================
// Stored strictly under: users/{uid}/saved_items/{documentId}

export async function listSavedItems(uid) {
  const fb = await ensureConfigured();
  const colRef = collection(fb.db, "users", uid, "saved_items");
  const q = query(colRef, orderBy("createdAt", "desc"));
  const snap = await getDocs(q);
  return snap.docs.map((d) => ({ id: d.id, ...d.data() }));
}

export async function addSavedItem(uid, title, category = "Screening Note") {
  const fb = await ensureConfigured();
  const colRef = collection(fb.db, "users", uid, "saved_items");
  const docRef = await addDoc(colRef, {
    title: String(title).trim(),
    category: String(category).trim(),
    completed: false,
    ownerUid: uid,
    createdAt: serverTimestamp(),
  });
  return docRef.id;
}

export async function toggleSavedItem(uid, documentId, completed) {
  const fb = await ensureConfigured();
  await updateDoc(doc(fb.db, "users", uid, "saved_items", documentId), {
    completed: Boolean(completed),
  });
}

export async function deleteSavedItem(uid, documentId) {
  const fb = await ensureConfigured();
  await deleteDoc(doc(fb.db, "users", uid, "saved_items", documentId));
}
