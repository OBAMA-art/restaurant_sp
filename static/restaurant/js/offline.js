// File d'attente locale des ventes saisies hors ligne (étape 2).
// Stockée dans le navigateur (localStorage) ; sera envoyée au serveur à l'étape 3.
(function () {
  var KEY = 'sp_pending_ventes';
  var OPS_KEY = 'sp_pending_ops';   // corrections/suppressions de ventes DÉJÀ sur le serveur
  var _syncing = null;              // verrou anti-réentrance (évite 2 synchros en parallèle = doublons)

  function read() {
    try { return JSON.parse(localStorage.getItem(KEY)) || []; }
    catch (e) { return []; }
  }
  function write(arr) {
    try { localStorage.setItem(KEY, JSON.stringify(arr)); } catch (e) {}
  }
  function readOps() {
    try { return JSON.parse(localStorage.getItem(OPS_KEY)) || []; }
    catch (e) { return []; }
  }
  function writeOps(arr) {
    try { localStorage.setItem(OPS_KEY, JSON.stringify(arr)); } catch (e) {}
  }
  function getCookie(name) {
    var m = document.cookie.match('(^|;)\\s*' + name + '\\s*=\\s*([^;]+)');
    return m ? m.pop() : '';
  }

  window.SPOffline = {
    addVente: function (v) {
      var arr = read();
      v.localId = 'local-' + Date.now() + '-' + Math.floor(Math.random() * 100000);
      v.createdAt = new Date().toISOString();
      arr.push(v);
      write(arr);
      return v;
    },
    getVentes: function () { return read(); },
    updateVente: function (localId, data) {
      var arr = read();
      for (var i = 0; i < arr.length; i++) {
        if (arr[i].localId === localId) {
          arr[i].date = data.date; arr[i].amount = data.amount; arr[i].client = data.client;
          break;
        }
      }
      write(arr);
    },
    removeVente: function (localId) {
      write(read().filter(function (x) { return x.localId !== localId; }));
    },
    count: function () { return read().length; },
    clear: function () { write([]); },

    // --- Corrections / suppressions de ventes DÉJÀ sur le serveur (étape 5b) ---
    // Une op = { opId, type:'edit'|'delete', serverId, date?, amount?, client? }.
    // Une seule op par serverId (la dernière gagne ; une suppression annule une correction).
    getOps: function () { return readOps(); },
    opsCount: function () { return readOps().length; },
    clearOps: function () { writeOps([]); },
    getOpFor: function (serverId) {
      var ops = readOps();
      for (var i = 0; i < ops.length; i++) { if (String(ops[i].serverId) === String(serverId)) return ops[i]; }
      return null;
    },
    removeOp: function (opId) {
      writeOps(readOps().filter(function (o) { return o.opId !== opId; }));
    },
    removeOpFor: function (serverId) {
      writeOps(readOps().filter(function (o) { return String(o.serverId) !== String(serverId); }));
    },
    addEditOp: function (serverId, data) {
      var ops = readOps().filter(function (o) { return String(o.serverId) !== String(serverId); });
      ops.push({ opId: 'op-' + Date.now() + '-' + Math.floor(Math.random() * 100000),
                 type: 'edit', serverId: String(serverId),
                 date: data.date, amount: data.amount, client: data.client });
      writeOps(ops);
    },
    addDeleteOp: function (serverId) {
      var ops = readOps().filter(function (o) { return String(o.serverId) !== String(serverId); });
      ops.push({ opId: 'op-' + Date.now() + '-' + Math.floor(Math.random() * 100000),
                 type: 'delete', serverId: String(serverId) });
      writeOps(ops);
    },

    // Total en attente (nouvelles ventes + corrections/suppressions).
    pendingTotal: function () { return read().length + readOps().length; },

    // Envoie au serveur les ventes en attente (séquentiellement). Renvoie le
    // nombre réellement synchronisé. Sur échec réseau/serveur, on s'arrête et on
    // garde le reste ; sur 410 (cycle clôturé) la vente est lâchée (cycle figé).
    sync: function () {
      var items = read();
      if (!items.length || !navigator.onLine) return Promise.resolve(0);
      var tok = getCookie('csrftoken');
      var synced = 0;
      var self = this;
      return items.reduce(function (p, v) {
        return p.then(function () {
          // relire la version FRAÎCHE (l'utilisatrice a pu la corriger depuis le snapshot)
          var cur = read().filter(function (x) { return x.localId === v.localId; })[0];
          if (!cur) return;   // déjà retirée
          var body = 'date=' + encodeURIComponent(cur.date || '') +
                     '&amount=' + encodeURIComponent(cur.amount) +
                     '&client=' + encodeURIComponent(cur.client || '') +
                     '&client_uid=' + encodeURIComponent(cur.localId || '') +
                     '&marche_id=' + encodeURIComponent(cur.marcheId || '');
          return fetch('/marche/vente/sync/', {
            method: 'POST',
            headers: { 'X-CSRFToken': tok, 'Content-Type': 'application/x-www-form-urlencoded' },
            body: body,
          }).then(function (resp) {
            if (resp.ok) {
              return resp.json().then(function (j) { return !!j.ok; }, function () { return false; })
                .then(function (ok) { if (ok) return true; throw new Error('stop'); });
            }
            if (resp.status === 410 || resp.status === 400) return true;   // cycle clos / invalide -> on lâche
            throw new Error('stop');   // 403/409/5xx/réseau -> on réessaiera
          }).then(function () {
            self.removeVente(cur.localId); synced++;
          });
        });
      }, Promise.resolve()).then(function () { return synced; }, function () { return synced; });
    },

    // Rejoue au serveur les corrections/suppressions de ventes serveur. Renvoie le
    // nombre traité. Sur échec réseau/serveur, on s'arrête et on garde le reste.
    syncOps: function () {
      var ops = readOps();
      if (!ops.length || !navigator.onLine) return Promise.resolve(0);
      var tok = getCookie('csrftoken');
      var processed = 0;
      var self = this;
      return ops.reduce(function (p, op) {
        return p.then(function () {
          var url, body;
          if (op.type === 'delete') {
            url = '/marche/vente/' + encodeURIComponent(op.serverId) + '/delete-sync/';
            body = '';
          } else {
            url = '/marche/vente/' + encodeURIComponent(op.serverId) + '/edit-sync/';
            body = 'date=' + encodeURIComponent(op.date || '') +
                   '&amount=' + encodeURIComponent(op.amount) +
                   '&client=' + encodeURIComponent(op.client || '');
          }
          return fetch(url, {
            method: 'POST',
            headers: { 'X-CSRFToken': tok, 'Content-Type': 'application/x-www-form-urlencoded' },
            body: body,
          }).then(function (resp) {
            if (resp.ok) {
              return resp.json().then(function (j) { return !!j.ok; }, function () { return false; })
                .then(function (ok) { if (ok) return true; throw new Error('retry'); });
            }
            // 410 (vente disparue / cycle clôturé) ou 400 (donnée invalide) = échec définitif : on lâche l'op.
            if (resp.status === 410 || resp.status === 400) return true;
            throw new Error('retry');   // 403, 409, 5xx, réseau : on réessaiera
          }).then(function () {
            self.removeOp(op.opId); processed++;
          });
        });
      }, Promise.resolve()).then(function () { return processed; }, function () { return processed; });
    },

    // Tout synchroniser : d'abord les nouvelles ventes, puis les corrections.
    // Anti-réentrance : si une synchro est déjà en vol, on renvoie la même promesse
    // (sinon online + load + bouton pourraient lancer 2 envois -> ventes en double).
    syncAll: function () {
      if (_syncing) return _syncing;
      var self = this;
      _syncing = this.sync()
        .then(function (nv) { return self.syncOps().then(function (no) { return { ventes: nv, ops: no }; }); })
        .then(function (r) { _syncing = null; return r; }, function (e) { _syncing = null; throw e; });
      return _syncing;
    },
  };
})();
