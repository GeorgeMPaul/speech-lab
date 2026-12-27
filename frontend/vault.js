/* Speech Elf — each person's saved recordings and transcripts, encrypted.

   Saved copies live only in this browser, never on the server. They are locked
   with a random data key (AES-GCM). The server keeps that data key only in
   locked form, twice: once locked with the person's password and once with the
   recovery key they wrote down. So another user of the same browser sees
   nothing, and a password reset by itself does not open anyone's old copies.

   While someone is signed in, this browser holds their data key in a form that
   can't be exported. It is deleted on sign-out and when the sign-in page opens. */

const Vault = (() => {
  "use strict";
  const DB = "speech-elf-private";
  const OLD_DB = "speech-elf"; // before accounts were kept apart; not encrypted
  const ROUNDS = 600000;

  const ask = (rq) => new Promise((res, rej) => {
    rq.onsuccess = () => res(rq.result);
    rq.onerror = () => rej(rq.error);
  });

  async function withDB(name, upgrade, work) {
    const rq = indexedDB.open(name, 1);
    rq.onupgradeneeded = () => upgrade(rq.result);
    const db = await ask(rq);
    try { return await work(db); } finally { db.close(); }
  }

  const store = (name, mode, fn) => withDB(DB, (db) => {
    db.createObjectStore("items", { keyPath: ["user", "id", "part"] });
    db.createObjectStore("keys", { keyPath: "id" });
  }, async (db) => {
    const tx = db.transaction(name, mode);
    const done = new Promise((res, rej) => {
      tx.oncomplete = res;
      tx.onerror = tx.onabort = () => rej(tx.error);
    });
    const out = await fn(tx.objectStore(name));
    await done;
    return out;
  });

  const oldStore = (mode, fn) => withDB(OLD_DB, (db) => {
    db.createObjectStore("jobs", { keyPath: "id" });
  }, (db) => fn(db.transaction("jobs", mode).objectStore("jobs")));

  const mine = (user, id) => id === undefined
    ? IDBKeyRange.bound([user], [user, []])
    : IDBKeyRange.bound([user, id], [user, id, []]);

  const tag = (user, id, part) => new TextEncoder().encode(JSON.stringify([user, id, part]));

  /* ---- keys ---- */

  const b64 = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf)));
  const unb64 = (str) => Uint8Array.from(atob(str), (c) => c.charCodeAt(0));

  async function wrappingKey(secret, salt) {
    const base = await crypto.subtle.importKey(
      "raw", new TextEncoder().encode(secret), "PBKDF2", false, ["deriveKey"]);
    return crypto.subtle.deriveKey(
      { name: "PBKDF2", hash: "SHA-256", iterations: ROUNDS, salt },
      base, { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
  }

  async function wrap(user, secret, raw) {
    const salt = crypto.getRandomValues(new Uint8Array(16));
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const data = await crypto.subtle.encrypt(
      { name: "AES-GCM", iv, additionalData: tag(user, 0, "key") },
      await wrappingKey(secret, salt), raw);
    return { salt: b64(salt), iv: b64(iv), data: b64(data) };
  }

  /* The data key, or null if the secret is not the right one. */
  async function unwrap(user, secret, box) {
    const key = await wrappingKey(secret, unb64(box.salt));
    try {
      return await crypto.subtle.decrypt(
        { name: "AES-GCM", iv: unb64(box.iv), additionalData: tag(user, 0, "key") },
        key, unb64(box.data));
    } catch { return null; }
  }

  async function hold(user, raw) {
    const key = await crypto.subtle.importKey(
      "raw", raw, "AES-GCM", false, ["encrypt", "decrypt"]);
    await store("keys", "readwrite", (s) => ask(s.put({ id: "current", user, key })));
  }

  /* Recovery key: about 158 random bits, without the look-alikes 0/O and 1/I/L. */
  const LETTERS = "23456789ABCDEFGHJKMNPQRSTUVWXYZ";
  function newRecoveryKey() {
    let out = "";
    while (out.length < 32) {
      const n = crypto.getRandomValues(new Uint8Array(1))[0];
      if (n < 248) out += LETTERS[n % 31]; // 248 = 8 × 31, so no letter is favoured
    }
    return out.match(/.{1,4}/g).join("-");
  }
  const tidy = (typed) => typed.toUpperCase().replace(/[^A-Z0-9]/g, "");

  /* First sign-in: → { vault (for the server), recoveryKey (for the person) } */
  async function create(user, password) {
    const raw = crypto.getRandomValues(new Uint8Array(32));
    const recoveryKey = newRecoveryKey();
    const vault = {
      password: await wrap(user, password, raw),
      recovery: await wrap(user, tidy(recoveryKey), raw),
    };
    return { vault, recoveryKey, hold: () => hold(user, raw) };
  }

  /* Normal sign-in: false if the password was reset since. */
  async function unlock(user, password, vault) {
    const raw = await unwrap(user, password, vault.password);
    if (raw) await hold(user, raw);
    return !!raw;
  }

  /* After a reset: → the vault locked with the new password, or null. */
  async function recover(user, typedKey, password, vault) {
    const raw = await unwrap(user, tidy(typedKey), vault.recovery);
    if (!raw) return null;
    await hold(user, raw);
    return { password: await wrap(user, password, raw), recovery: vault.recovery };
  }

  const lock = () => store("keys", "readwrite", (s) => ask(s.clear()));

  async function keyFor(user) {
    const rec = await store("keys", "readonly", (s) => ask(s.get("current")));
    return rec && rec.user === user ? rec.key : null;
  }

  /* ---- saved copies ---- */

  async function seal(user, key, id, part, bytes) {
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const data = await crypto.subtle.encrypt(
      { name: "AES-GCM", iv, additionalData: tag(user, id, part) }, key, bytes);
    return { user, id, part, iv, data };
  }

  const open = (key, r) => crypto.subtle.decrypt(
    { name: "AES-GCM", iv: r.iv, additionalData: tag(r.user, r.id, r.part) }, key, r.data);

  /* `rev` is the number of the saved copy this one was made from, or null for a new
     one. → { rev } once saved. If another tab has saved or removed it since, nothing
     is written: → { other: "changed" } or { other: "gone" }. The recording never
     changes, so it is only written the first time, together with its transcript. */
  async function put(user, key, record, rev) {
    const { blob, ...rest } = record;
    const isNew = rev == null;
    const rows = [await seal(user, key, record.id, "text", new TextEncoder().encode(JSON.stringify(rest)))];
    if (isNew && blob) rows.push(await seal(user, key, record.id, "media", await blob.arrayBuffer()));
    return store("items", "readwrite", async (s) => {
      const now = await ask(s.get([user, record.id, "text"]));
      if (isNew ? now : !now || (now.rev || 0) !== rev) return { other: now ? "changed" : "gone" };
      rows[0].rev = isNew ? 1 : rev + 1;
      for (const row of rows) s.put(row);
      return { rev: rows[0].rev };
    });
  }

  /* → { records: [{ …, rev }], locked }; locked = saved under a key that was given up. */
  async function all(user, key) {
    const rows = await store("items", "readonly", (s) => ask(s.getAll(mine(user))));
    const records = [];
    let locked = 0;
    for (const r of rows) {
      if (r.part !== "text") continue;
      try {
        const rec = JSON.parse(new TextDecoder().decode(await open(key, r)));
        const m = rows.find((x) => x.id === r.id && x.part === "media");
        rec.blob = m ? new Blob([await open(key, m)], { type: rec.mime || "" }) : null;
        rec.rev = r.rev || 0;
        records.push(rec);
      } catch { locked++; }
    }
    return { records, locked };
  }

  const remove = (user, id) =>
    store("items", "readwrite", (s) => ask(s.delete(mine(user, id))));

  /* ---- copies saved by older versions ---- */

  const oldCount = () => oldStore("readonly", (s) => ask(s.count()));

  /* Encrypt them all for this person first; only then delete the open ones. */
  async function claimOld(user, key, newId) {
    const old = await oldStore("readonly", (s) => ask(s.getAll()));
    for (const r of old) {
      const saved = await put(user, key, { ...r, id: newId() }, null);
      if (saved.other) throw new Error("not saved");
    }
    await oldStore("readwrite", async (s) => { for (const r of old) await ask(s.delete(r.id)); });
  }

  return { create, unlock, recover, lock, keyFor, put, all, remove, oldCount, claimOld };
})();
