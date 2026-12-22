"use strict";

const signOutChannel = typeof BroadcastChannel === "function" ? new BroadcastChannel("campus-ai-account") : null;
const announceSignOut = () => window.dispatchEvent(new Event("campus:signout"));

signOutChannel?.addEventListener("message", (event) => {
  if (event.data === "sign-out") announceSignOut();
});

for (const logout of document.querySelectorAll("[data-sign-out]")) {
  logout.addEventListener("submit", () => {
    announceSignOut();
    signOutChannel?.postMessage("sign-out");
  });
}
