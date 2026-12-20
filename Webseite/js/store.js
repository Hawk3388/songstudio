"use strict";
// Die Sitzung bleibt nur in diesem Browser (IndexedDB). Nichts wird an einen Server geschickt.
(function (root) {
  // Der Name stammt aus der Zeit als Spurwerk Web und bleibt, damit offene Sitzungen erhalten bleiben.
  const NAME = "spurwerk-web", VERSION = 1;
  // Beim Schließen eines Tabs bricht der Browser das letzte IndexedDB-Schreiben oft ab.
  // Der Projektstand wartet dann hier (synchron geschrieben) bis zum nächsten Öffnen.
  const PENDING = "songstudio-pending";
  let opening = null;
  const saved = new Set();   // written or being written
  const stored = new Set();  // surely in IndexedDB
  let pendingCount = 0;

  function open() {
    if (!opening) {
      opening = new Promise((resolve, reject) => {
        if (!root.indexedDB) { reject(new Error("Der Browser kann keine Sitzung speichern.")); return; }
        const request = indexedDB.open(NAME, VERSION);
        request.onupgradeneeded = () => {
          const db = request.result;
          if (!db.objectStoreNames.contains("assets")) db.createObjectStore("assets", { keyPath: "id" });
          if (!db.objectStoreNames.contains("meta")) db.createObjectStore("meta");
        };
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
    }
    return opening;
  }

  function done(tx) {
    return new Promise((resolve, reject) => {
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error || new Error("Speichern abgebrochen."));
    });
  }

  const ask = request => new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });

  const idsOf = state => {
    const ids = new Set();
    for (const t of state.tracks) for (const id of root.SW.model.assetIds(Object.assign({ clips: [] }, t))) ids.add(id);
    return ids;
  };

  function forget() {
    try { localStorage.removeItem(PENDING); } catch (error) {}
  }

  /** Write new assets once, then the project state. */
  async function save(state, assets) {
    const count = pendingCount;
    const db = await open();
    const tx = db.transaction(["assets", "meta"], "readwrite");
    const store = tx.objectStore("assets");
    const fresh = [];
    for (const id of idsOf(state)) {
      if (!saved.has(id) && assets.has(id)) {
        const a = assets.get(id);
        store.put({ id: a.id, channels: a.channels });
        saved.add(a.id);
        fresh.push(a.id);
      }
    }
    tx.objectStore("meta").put(state, "session");
    try {
      await done(tx);
    } catch (error) {
      for (const id of fresh) saved.delete(id);
      throw error;
    }
    for (const id of fresh) stored.add(id);
    // Only a save that began after the last emergency copy makes that copy obsolete.
    if (count === pendingCount) forget();
  }

  /**
   * Keep the project state synchronously when the page goes away.
   * Only when every recording it needs is surely in IndexedDB already.
   */
  function pending(state) {
    for (const id of idsOf(state)) if (!stored.has(id)) return false;
    try {
      localStorage.setItem(PENDING, JSON.stringify(state));
      pendingCount++;
      return true;
    } catch (error) {
      return false;
    }
  }

  function readPending() {
    try {
      const text = localStorage.getItem(PENDING);
      return text ? JSON.parse(text) : null;
    } catch (error) {
      return null;
    }
  }

  /** The recordings of a state, or null when one is missing. */
  async function recordsOf(db, state) {
    const tx = db.transaction("assets", "readonly");
    const records = [];
    for (const id of idsOf(state)) {
      const record = await ask(tx.objectStore("assets").get(id));
      if (!record) return null;
      records.push(record);
    }
    return records;
  }

  async function load() {
    const db = await open();
    const late = readPending();
    let state = await ask(db.transaction("meta", "readonly").objectStore("meta").get("session"));
    let assets = null;
    if (late && late.tracks) {
      // The emergency copy is newer than the stored session; it is used when nothing is missing.
      assets = await recordsOf(db, late);
      if (assets) {
        state = late;
        const fix = db.transaction("meta", "readwrite");
        fix.objectStore("meta").put(late, "session");
        await done(fix);
      }
      forget();
    }
    if (!state || !state.tracks || !state.tracks.length) return null;
    if (!assets || state !== late) assets = await recordsOf(db, state);
    if (!assets) throw new Error("Eine Aufnahme der letzten Sitzung fehlt.");
    for (const record of assets) { saved.add(record.id); stored.add(record.id); }
    return { state, assets };
  }

  /** Remove recordings that the current session no longer uses. */
  async function prune(keep) {
    const db = await open();
    const tx = db.transaction("assets", "readwrite");
    const store = tx.objectStore("assets");
    const keys = await ask(store.getAllKeys());
    for (const key of keys) {
      if (!keep.has(key)) { store.delete(key); saved.delete(key); stored.delete(key); }
    }
    await done(tx);
  }

  async function clear() {
    const db = await open();
    const tx = db.transaction(["assets", "meta"], "readwrite");
    tx.objectStore("assets").clear();
    tx.objectStore("meta").clear();
    saved.clear();
    stored.clear();
    forget();
    await done(tx);
  }

  async function settings(value) {
    const db = await open();
    const tx = db.transaction("meta", value === undefined ? "readonly" : "readwrite");
    if (value === undefined) return (await ask(tx.objectStore("meta").get("settings"))) || {};
    tx.objectStore("meta").put(value, "settings");
    await done(tx);
    return value;
  }

  root.SW.store = { save, load, prune, clear, settings, pending };
})(window);
