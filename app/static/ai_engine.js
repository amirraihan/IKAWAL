/* IKAWAL AI — enjin modul AI di sisi pelanggan (100% dalam browser).
 *
 * Semua peraturan, senarai nilai dan klasifikasi dijana daripada data semasa
 * (localStorage 'iringkawal_bpk_2026_data_v1') — tiada API luar, tiada nilai dummy.
 * Padanan dengan ikawal/dataset_rules.py, risk_scoring.py, decision_support.py.
 */
window.IKAWAL_AI = (function () {
  "use strict";

  var STORAGE_KEY = "iringkawal_bpk_2026_data_v1";

  // Kapasiti lalai — SUMBER: tetapan lalai (bukan data); sentiasa ditanda "perlu disahkan".
  var CAP = { DIKK: 1500, DIP: 1200 };
  var CAP_SOURCE = "tetapan lalai klien (config.py depot_capacity); belum disahkan";
  var CAP_STATUS = "perlu disahkan";
  var WARN_PCT = 0.90;
  var STD_REMAN_DAYS = 14;
  var HORIZON = 4;
  var HISTORY_WEEKS = 26;

  var WEIGHTS = {
    ends_today_or_overdue: 40, ends_in_1_3_days: 25, tindakan_pending: 15,
    dna_rayuan: 10, extended_over_14: 10, repeat_case: 10, age_60_plus: 10,
    depot_near_capacity: 5
  };
  var PENDING = "BELUM MUKTAMAD";
  var REVIEW = "PERLU SEMAKAN DATA";
  var STATUS_MUKTAMAD = "Muktamad", STATUS_BELUM = "Belum Muktamad", STATUS_SEMAK = "Perlu Semakan Data";
  var WORKLIST_PRIORITY = "Keutamaan Kerja (Belum Muktamad)";
  var WORKLIST_SELESAI = "Selesai, Tutup Fail";
  var WORKLIST_SEMAK = "Perlu Semakan Data";
  var ACTION = {
    "Kritikal": "Bertindak hari ini: rakam TINDAKAN (usir / bebas) atau mohon lanjutan; naikkan kepada Ketua Depot.",
    "Tinggi": "Dalam 48 jam: siapkan draf lanjutan atau selesaikan langkah ujian DNA / rayuan.",
    "Sederhana": "Minggu ini: semak semula kes atau lengkapkan dokumen sokongan.",
    "Rendah": "Pantau.",
    "Perlu Semakan Data": "Perlu Semakan Data — sahkan nilai TINDAKAN sebelum tindakan seterusnya."
  };
  var REPEAT = ["TANGKAP SEMULA", "TAHAN SEMULA", "ULANG", "BERULANG"];
  var BLN = ["Januari", "Februari", "Mac", "April", "Mei", "Jun", "Julai", "Ogos", "September", "Oktober", "November", "Disember"];
  var PENDING_TOKENS = ["SAMBUNG", "BELUM", "PENDING", "DNA", "RAYUAN", "TANGGUH", "TANGGAH", "LANJUT"];

  /* ------------------------- helpers ------------------------- */
  function pad(n) { return String(n).padStart(2, "0"); }
  function txt(v) { return v === null || v === undefined ? "" : String(v).replace(/\s+/g, " ").trim(); }
  function up(v) { return txt(v).toUpperCase(); }
  function today() { var n = new Date(); return new Date(n.getFullYear(), n.getMonth(), n.getDate()); }
  function daysBetween(a, b) { return Math.round((a - b) / 86400000); }

  function toDate(v) {
    if (v instanceof Date && !isNaN(v)) return new Date(v.getFullYear(), v.getMonth(), v.getDate());
    if (typeof v === "number" && isFinite(v)) {
      var d = new Date(Date.UTC(1899, 11, 30) + Math.round(v) * 86400000);
      return new Date(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate());
    }
    var s = txt(v); if (!s) return null;
    var m = s.match(/^(\d{1,2})[.\-\/](\d{1,2})[.\-\/](\d{4})$/);
    if (m) return new Date(+m[3], +m[2] - 1, +m[1]);
    m = s.match(/^(\d{4})[.\-\/](\d{1,2})[.\-\/](\d{1,2})/);
    if (m) return new Date(+m[1], +m[2] - 1, +m[3]);
    return null;
  }
  function iso(d) { return d ? d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()) : null; }
  function ym(d) { return d ? d.getFullYear() + "-" + pad(d.getMonth() + 1) : ""; }

  function depotMap(v) {
    var k = up(v);
    if (!k) return "TIDAK DINYATAKAN";
    if (k === "DIKK" || k === "DIP") return k;
    if (k === "PAPAR") return "DIP";
    if (k === "KOTA KINABALU") return "DIKK";
    // Nilai depot baharu dikekalkan (bukan digabung menjadi satu placeholder).
    return k;
  }
  function depotDisplay(d) {
    if (d === "DIKK") return "Kota Kinabalu";
    if (d === "DIP") return "Papar";
    var s = txt(d);
    if (!s) return s;
    if (s === s.toUpperCase()) return s.toLowerCase().replace(/\b\w/g, function (m) { return m.toUpperCase(); });
    return s;
  }

  /* Klasifikasi Tindakan — nilai tepat dikekalkan; tiada andaian Bebas=AMARAN. */
  function tindakanInfo(v) {
    var raw = txt(v), r = raw.toUpperCase();
    if (!r) return { value: raw, status: STATUS_BELUM, kod: PENDING, muktamad: false, perlu_semakan: false };
    var isPending = PENDING_TOKENS.some(function (t) { return r.indexOf(t) >= 0; });
    var isFinalWord = /USIR|BEBAS|BATAL/.test(r);
    if (isPending && !isFinalWord) return { value: raw, status: STATUS_BELUM, kod: PENDING, muktamad: false, perlu_semakan: false };
    if (r.indexOf("BATAL") >= 0) return { value: raw, status: STATUS_MUKTAMAD, kod: "BATAL PAS", muktamad: true, perlu_semakan: false };
    if (r.indexOf("BEBAS") >= 0) {
      return { value: raw, status: STATUS_MUKTAMAD, kod: r.indexOf("AMARAN") >= 0 ? "BEBAS DENGAN AMARAN" : "BEBAS", muktamad: true, perlu_semakan: false };
    }
    if (/USIR|\bUSR\b|\bUSI\b|DEPORT|BLI|RAI/.test(r)) {
      var kod = r.indexOf("BLI") >= 0 ? "USIR + BLI" : r.indexOf("RAI") >= 0 ? "USIR + RAI" : "USIR";
      return { value: raw, status: STATUS_MUKTAMAD, kod: kod, muktamad: true, perlu_semakan: false };
    }
    return { value: raw, status: STATUS_SEMAK, kod: REVIEW, muktamad: false, perlu_semakan: true };
  }
  function classifyTindakan(v) { return tindakanInfo(v).kod; }

  function classifyActGroup(v) {
    var r = up(v);
    if (!r || r === "-" || r === "NIL" || r === "TIADA") return "Lain-lain / Tidak Jelas";
    if (/\bIMMG\b|IMIGRESEN|IMMIGRATION|IMIGRATION/.test(r)) return "Akta Imigresen 1959/63";
    if (/\bADB\b|DADAH|BERBAHAYA|DANGEROUS\s*DRUGS/.test(r)) return "Akta Dadah Berbahaya 1952";
    if (/\bKK\b|KANUN|KESESAKSAAN|PENAL/.test(r)) return "Kanun Keseksaan";
    if (/\bKASTAM\b|CUSTOMS/.test(r)) return "Akta Kastam 1967";
    if (/ATIPSOM|PEMERDAGANGAN|TRAFFICKING/.test(r)) return "Akta Anti-Pemerdagangan Orang 2007";
    return "Lain-lain / Tidak Jelas";
  }
  function normSection(v) {
    var t = txt(v); if (!t) return "Tidak dinyatakan";
    t = t.replace(/\u00a9/g, "(C)").replace(/©/g, "(C)");
    t = t.replace(/\s+/g, " ").toUpperCase();
    t = t.replace(/\(\s+([A-Z0-9]+)\s+\)/g, "($1)").replace(/\(\s+([A-Z0-9]+)\)/g, "($1)").replace(/\(([A-Z0-9]+)\s+\)/g, "($1)");
    return t;
  }
  function ageBand(umur) {
    var a = parseInt(umur, 10); if (isNaN(a)) return "-";
    if (a < 18) return "<18"; if (a <= 29) return "18-29"; if (a <= 44) return "30-44"; if (a <= 59) return "45-59"; return "60+";
  }
  function ageBand4(umur) { var b = ageBand(umur); return b === "-" ? "Tidak diketahui" : b; }
  function isRepeat(catatan) { var r = up(catatan); return REPEAT.some(function (k) { return r.indexOf(k) >= 0; }); }
  function isDnaRayuan(catatan, suratRayuan) {
    var s = up(suratRayuan);
    if (s && ["TIADA", "-", "NIL", "TIDAK", "NO", "TIDAK ADA"].indexOf(s) < 0) return true;
    var c = up(catatan);
    return /DNA|RAYUAN|TANGGUH|TANGGAH/.test(c);
  }
  function dateAnomalyReasons(start, end, ref) {
    var out = [], s = toDate(start), e = toDate(end);
    var yr = ref.getFullYear();
    if (!s) out.push("tarikh_masuk_kosong");
    if (!e) out.push("tarikh_tamat_tidak_sah");
    if (s && e) {
      if (e < s) out.push("tamat_sebelum_masuk");
      if (daysBetween(e, s) + 1 > 365) out.push("tempoh_lebih_365_hari");
      if (e.getFullYear() > yr + 1) out.push("tahun_tamat_janggal");
    }
    return out;
  }
  function isDateAnomaly(start, end, ref) {
    return dateAnomalyReasons(start, end, ref).some(function (r) {
      return ["tamat_sebelum_masuk", "tempoh_lebih_365_hari", "tahun_tamat_janggal", "tarikh_tamat_tidak_sah"].indexOf(r) >= 0;
    });
  }
  function labelFor(score) { return score >= 60 ? "Kritikal" : score >= 35 ? "Tinggi" : score >= 15 ? "Sederhana" : "Rendah"; }

  /* ------------------------- read browser data ------------------------- */
  function readRaw() {
    var raw = null;
    try { raw = localStorage.getItem(STORAGE_KEY); } catch (e) { }
    if (!raw) return null;
    try { var arr = JSON.parse(raw); return Array.isArray(arr) && arr.length ? arr : null; } catch (e) { return null; }
  }
  function toEngine(o) {
    return {
      _id: o._id, nama: txt(o.nama), jantina: up(o.jantina), umur: o.umur,
      bangsa: txt(o.bangsa), warganegara: txt(o.warganegara), dokumen: txt(o.dokumen),
      no_reman: txt(o.noReman), nama_pegawai: txt(o.pegawai), fail: txt(o.nomborFail),
      depot: depotMap(o.depot), catatan: txt(o.catatan), tindakan: txt(o.tindakan),
      kesalahan: txt(o.kesalahan),
      tarikh_masuk: txt(o.tarikhMasuk), tarikh_tamat_reman_raw: txt(o.tarikhTamat),
      surat_rayuan: txt(o.suratRayuan || o.surat_rayuan),
      tarikh_dibebaskan: txt(o.tarikhDibebaskan || o.tarikh_dibebaskan),
      cara_bebas: txt(o.caraBebas || o.cara_bebas)
    };
  }
  function readRecords() {
    var raw = readRaw();
    if (!raw) return null;
    return raw.map(toEngine);
  }

  /* ------------------------- E3 features + E5/E6/E7 ------------------------- */
  function headcount(recs, ref) {
    var head = {};
    recs.forEach(function (r) {
      if (isDateAnomaly(r.tarikh_masuk, r.tarikh_tamat_reman_raw, ref)) return;
      var s = toDate(r.tarikh_masuk), e = toDate(r.tarikh_tamat_reman_raw);
      if (s && e && s <= ref && e >= ref) head[r.depot] = (head[r.depot] || 0) + 1;
    });
    return head;
  }
  function enrich(records, ref) {
    ref = ref || today();
    var recs = records.map(function (o) {
      var start = toDate(o.tarikh_masuk), end = toDate(o.tarikh_tamat_reman_raw);
      var info = tindakanInfo(o.tindakan);
      var tindakan_kod = info.kod;
      var tempoh = start && end ? daysBetween(end, start) + 1 : null;
      var hari = end ? daysBetween(end, ref) : null;
      var status = info.status === STATUS_SEMAK ? "Perlu Semakan Data"
        : info.muktamad ? "Selesai"
          : hari === null ? "Aktif"
            : hari < 0 ? "Tertunggak" : hari === 0 ? "Tamat hari ini" : hari <= 3 ? "Tamat <= 3 hari" : "Aktif";
      var semakan = dateAnomalyReasons(o.tarikh_masuk, o.tarikh_tamat_reman_raw, ref);
      return {
        _id: o._id, no_reman: o.no_reman, nama: o.nama, jantina: o.jantina, umur: o.umur,
        bangsa: o.bangsa, warganegara: o.warganegara, dokumen: o.dokumen, nama_pegawai: o.nama_pegawai,
        fail: o.fail, depot: o.depot, catatan: o.catatan, tindakan: o.tindakan, kesalahan: o.kesalahan,
        tarikh_masuk: o.tarikh_masuk, tarikh_tamat_reman_raw: o.tarikh_tamat_reman_raw,
        tarikh_reman_mula: iso(start), tarikh_reman_tamat: iso(end), tempoh_reman: tempoh,
        hari_berbaki: hari, tindakan_kod: tindakan_kod, tindakan_status: info.status,
        status_reman: status, is_dna_rayuan: isDnaRayuan(o.catatan, o.surat_rayuan),
        data_semakan: semakan,
        perlu_semakan_data: semakan.length > 0 || info.perlu_semakan,
        akta: classifyActGroup(o.kesalahan), kumpulan_umur: ageBand(o.umur), flag_ulang: isRepeat(o.catatan)
      };
    });

    // Kapasiti daripada jumlah tahanan semasa sebenar (pertindihan tarikh sah)
    var head = headcount(records, ref);
    var occ = {};
    Object.keys(CAP).forEach(function (d) { occ[d] = (head[d] || 0) / CAP[d]; });

    recs.forEach(function (r) {
      if (r.tindakan_status === STATUS_SEMAK) {
        r.risk_score = null; r.risk_label = "Perlu Semakan Data"; r.scoring_excluded = true;
        r.risk_reasons = ["Tindakan '" + r.tindakan + "' tidak dikenali — perlu semakan data sebelum skor dikira"];
        r.worklist_group = WORKLIST_SEMAK; r.alert_tier = "none";
        r.recommended_action = "Perlu Semakan Data — sahkan nilai TINDAKAN sebelum tindakan seterusnya.";
        r._invalid = true;
        return;
      }
      if (r.tindakan_status === STATUS_MUKTAMAD) {
        r.risk_score = 0; r.risk_label = "Rendah"; r.scoring_excluded = false;
        r.risk_reasons = ["Kes muktamad (Tindakan: " + r.tindakan + ") — tiada skor umur/tempoh"];
        r.worklist_group = WORKLIST_SELESAI; r.alert_tier = "none";
        r.recommended_action = "Selesai, Tutup Fail — sahkan dokumen dan tutup fail.";
        r._invalid = r.data_semakan.length > 0;
        return;
      }
      var score = 0, reasons = [];
      if (r.hari_berbaki !== null && r.hari_berbaki <= 0) { score += WEIGHTS.ends_today_or_overdue; reasons.push("Reman tamat hari ini / tertunggak dan TINDAKAN belum muktamad"); }
      else if (r.hari_berbaki !== null && r.hari_berbaki >= 1 && r.hari_berbaki <= 3) { score += WEIGHTS.ends_in_1_3_days; reasons.push("Reman tamat dalam 1-3 hari"); }
      if (r.tindakan_kod === PENDING) { score += WEIGHTS.tindakan_pending; reasons.push("TINDAKAN belum muktamad"); }
      if (r.is_dna_rayuan) { score += WEIGHTS.dna_rayuan; reasons.push("Terdapat DNA/rayuan dalam CATATAN atau SURAT RAYUAN"); }
      if (r.tempoh_reman && r.tempoh_reman > STD_REMAN_DAYS && r.tempoh_reman <= 365) { score += WEIGHTS.extended_over_14; reasons.push("Tempoh reman " + r.tempoh_reman + " hari (> " + STD_REMAN_DAYS + ": kemungkinan lanjutan)"); }
      if (r.flag_ulang) { score += WEIGHTS.repeat_case; reasons.push("Kes berulang (tangkap semula / tahan semula)"); }
      if (r.umur && parseInt(r.umur, 10) >= 60) { score += WEIGHTS.age_60_plus; reasons.push("Umur 60 tahun ke atas (rentan)"); }
      if (occ[r.depot] !== undefined && occ[r.depot] >= 0.90) { score += WEIGHTS.depot_near_capacity; reasons.push("Depot melebihi 90% kapasiti (sumber kapasiti: " + CAP_SOURCE + " — " + CAP_STATUS + ")"); }
      if (r.hari_berbaki !== null && r.hari_berbaki < 0 && score < 60) {
        score = 60; reasons.push("Override tertunggak: skor dinaikkan ke 60 (Kritikal)");
      }
      score = Math.min(score, 100);
      r.risk_score = score; r.risk_label = labelFor(score); r.risk_reasons = reasons;
      r.worklist_group = WORKLIST_PRIORITY; r.scoring_excluded = false;

      var tier = "none";
      if (r.hari_berbaki !== null) {
        if (r.hari_berbaki < 0) tier = "overdue";
        else if (r.hari_berbaki === 0) tier = "due_today";
        else if (r.hari_berbaki === 1) tier = "d1";
        else if (r.hari_berbaki <= 3) tier = "d3";
      }
      r.alert_tier = tier;
      var act = ACTION[r.risk_label] || "Pantau.";
      if (tier === "overdue" && r.tindakan_kod === PENDING) act = "Segera: tetapkan TINDAKAN atau mohon lanjutan reman; maklum Ketua Depot.";
      r.recommended_action = act;
      r._invalid = r.data_semakan.length > 0;
    });
    return recs;
  }

  /* ------------------------- UC-2 ------------------------- */
  function summary(records) {
    var ref = today();
    var recs = enrich(records, ref);
    var terc = 0, soon = 0, usir = 0, bebas = 0, pending = 0, semak = 0, act = 0;
    var byRisk = {}, byStatus = {}, invalid = 0;
    recs.forEach(function (r) {
      if (r.status_reman === "Tertunggak") terc++;
      if (r.status_reman === "Tamat <= 3 hari") soon++;
      if (r.tindakan_kod.indexOf("USIR") === 0) usir++;
      if (r.tindakan_kod === "BEBAS" || r.tindakan_kod === "BEBAS DENGAN AMARAN") bebas++;
      if (r.tindakan_kod === PENDING) pending++;
      if (r.tindakan_kod === REVIEW) semak++;
      if (!isDateAnomaly(r.tarikh_masuk, r.tarikh_tamat_reman_raw, ref) && r.tarikh_reman_mula && r.tarikh_reman_tamat && r.tarikh_reman_mula <= iso(ref) && r.tarikh_reman_tamat >= iso(ref)) act++;
      byRisk[r.risk_label] = (byRisk[r.risk_label] || 0) + 1;
      byStatus[r.status_reman] = (byStatus[r.status_reman] || 0) + 1;
      if (r.perlu_semakan_data) invalid++;
    });
    var total = recs.length;
    return {
      count: total, invalid: invalid,
      by_risk: byRisk, by_status: byStatus,
      overview: {
        jumlah_reman: total, reman_aktif: act, tamat_3_hari: soon, tertunggak: terc,
        kes_belum_muktamad: pending, kes_perlu_semakan: semak,
        pct_usir: total ? Math.round(usir / total * 1000) / 10 : 0,
        pct_bebas: total ? Math.round(bebas / total * 1000) / 10 : 0
      }
    };
  }

  function worklist(records, limit) {
    limit = limit || 50;
    var recs = enrich(records, today()).filter(function (r) {
      return r.worklist_group === WORKLIST_PRIORITY && !r.scoring_excluded;
    });
    recs.sort(function (a, b) { return ((b.risk_score || 0) - (a.risk_score || 0)) || ((a.hari_berbaki === null ? 999 : a.hari_berbaki) - (b.hari_berbaki === null ? 999 : b.hari_berbaki)); });
    return recs.slice(0, limit);
  }

  /* Senarai nilai unik + klasifikasi Tindakan daripada data semasa (untuk Devin/UI). */
  function datasetRules(records) {
    var counts = {}, statusCounts = {}, issues = {}, tvals = [];
    var opt = { depot: {}, warganegara: {}, jantina: {}, pegawai: {}, tindakan: {}, tindakan_muktamad: {}, tindakan_belum_muktamad: {}, tindakan_perlu_semakan: {} };
    var ref = today();
    var semak = [];
    records.forEach(function (o) {
      var raw = o.tindakan !== undefined ? o.tindakan : o;
      var v = txt(raw);
      var info = tindakanInfo(v);
      counts[v] = (counts[v] || 0) + 1;
      statusCounts[info.status] = (statusCounts[info.status] || 0) + 1;
      if (isDnaRayuan(o.catatan || "", o.surat_rayuan || o.suratRayuan)) issues.dna = (issues.dna || 0) + 1;
    });
    Object.keys(counts).sort(function (a, b) { return counts[b] - counts[a]; }).forEach(function (v) {
      var info = tindakanInfo(v);
      var item = { value: v || "(Kosong)", count: counts[v], status: info.status, muktamad: info.muktamad, kod: info.kod, perlu_semakan: info.perlu_semakan };
      tvals.push(item);
      if (info.muktamad) opt.tindakan_muktamad[v || "(Kosong)"] = 1;
      else if (info.perlu_semakan) opt.tindakan_perlu_semakan[v || "(Kosong)"] = 1;
      else opt.tindakan_belum_muktamad[v || "(Kosong)"] = 1;
    });
    records.forEach(function (r) {
      ["depot", "warganegara", "jantina", "pegawai"].forEach(function (k) {
        var val = txt(r[k] || (k === "pegawai" ? r.nama_pegawai : "")); if (val) opt[k][val] = (opt[k][val] || 0) + 1;
      });
      var sem = dateAnomalyReasons(r.tarikh_masuk || r.tarikhMasuk, r.tarikh_tamat_reman_raw || r.tarikhTamat, ref);
      if (sem.length) semak.push({ no: r.no_reman || r.noReman, sebab: sem });
      if (r.tindakan !== undefined && tindakanInfo(r.tindakan).perlu_semakan) semak.push({ no: r.no_reman || r.noReman, sebab: ["Tindakan tidak dikenali: " + txt(r.tindakan)] });
    });
    return {
      tindakan_values: tvals,
      tindakan_status_counts: statusCounts,
      options: opt,
      perlu_semakan_count: semak.length,
      perlu_semakan: semak,
      ada_bebas_dengan_amaran: tvals.some(function (x) { return up(x.value) === "BEBAS DENGAN AMARAN"; })
    };
  }

  /* ------------------------- UC-3 ------------------------- */
  function weekStart(d) { // Monday-anchored
    var x = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    var dow = (x.getDay() + 6) % 7; x.setDate(x.getDate() - dow); return x;
  }
  function weeklyIntake(recs, depot) {
    var map = {};
    recs.forEach(function (r) {
      if (depot && r.depot !== depot) return;
      if (!r.tarikh_reman_mula) return;
      var d = toDate(r.tarikh_reman_mula); if (!d) return;
      var k = iso(weekStart(d)); map[k] = (map[k] || 0) + 1;
    });
    var keys = Object.keys(map).sort();
    if (!keys.length) return { weeks: [], counts: [] };
    var start = toDate(keys[0]), end = toDate(keys[keys.length - 1]);
    var weeks = [], counts = [];
    for (var d = new Date(start); d <= end; d.setDate(d.getDate() + 7)) {
      var k = iso(new Date(d)); weeks.push(k); counts.push(map[k] || 0);
    }
    return { weeks: weeks, counts: counts };
  }
  function maForecast(counts, horizon) {
    var w = Math.min(4, counts.length) || 1;
    var last = counts.slice(-w);
    var level = last.reduce(function (a, b) { return a + b; }, 0) / (last.length || 1);
    var mean = last.length ? level : 0;
    var sd = Math.sqrt(last.reduce(function (s, v) { return s + Math.pow(v - mean, 2); }, 0) / (last.length || 1));
    var pts = [];
    for (var i = 0; i < horizon; i++) pts.push({ yhat: Math.max(mean, 0), lo: Math.max(mean - 1.96 * sd, 0), hi: mean + 1.96 * sd });
    return pts;
  }
  function forecastDashboard(records) {
    var ref = today();
    var recs = enrich(records, ref);
    // Depot dari nilai unik data (bukan senarai tetap)
    var depotsPresent = {};
    recs.forEach(function (r) { if (r.depot && r.depot !== "TIDAK DINYATAKAN") depotsPresent[r.depot] = 1; });
    var depotKeys = Object.keys(depotsPresent).sort();
    var depots = [];
    depotKeys.concat(["SEMUA"]).forEach(function (dep) {
      var w = weeklyIntake(recs, dep === "SEMUA" ? null : dep);
      if (w.weeks.length < 2) return;
      var hist = w.weeks.map(function (k, i) { return { week: k, n: w.counts[i] }; }).slice(-HISTORY_WEEKS);
      var pts = maForecast(w.counts, HORIZON);
      var lastWeek = toDate(w.weeks[w.weeks.length - 1]);
      var forecast = pts.map(function (p, i) {
        var d = new Date(lastWeek); d.setDate(d.getDate() + 7 * (i + 1));
        return { week: iso(d), yhat: Math.round(p.yhat * 10) / 10, lo: Math.round(p.lo * 10) / 10, hi: Math.round(p.hi * 10) / 10 };
      });
      var total = Math.round(forecast.reduce(function (s, p) { return s + p.yhat; }, 0) * 10) / 10;
      var year = w.weeks[w.weeks.length - 1].slice(0, 4);
      var mcount = {};
      recs.forEach(function (r) {
        if (dep !== "SEMUA" && r.depot !== dep) return;
        if (!r.tarikh_reman_mula) return;
        var k = r.tarikh_reman_mula.slice(0, 7);
        if (k.slice(0, 4) === year) mcount[k] = (mcount[k] || 0) + 1;
      });
      var monthly = Object.keys(mcount).sort().map(function (k) { return { month: k, n: mcount[k] }; });
      depots.push({
        depot: dep, display: dep === "SEMUA" ? "Semua Depot" : depotDisplay(dep), model: "moving_avg", mape: null,
        history: hist, forecast: forecast,
        next_week: forecast.length ? forecast[0].yhat : null, total_horizon: total, monthly: monthly
      });
    });

    var head = headcount(records, ref);
    var capacity = [], warnings = [];
    var capKeys = Object.keys(CAP);
    Object.keys(depotsPresent).forEach(function (k) { if (capKeys.indexOf(k) < 0) capKeys.push(k); });
    capKeys.forEach(function (d) {
      var cap = CAP[d] || null, hc = head[d] || 0, pct = cap ? hc / cap : null;
      var src = cap ? CAP_SOURCE : CAP_SOURCE + " (tiada nilai kapasiti untuk depot ini)";
      capacity.push({ depot: d, display: depotDisplay(d), headcount: hc, capacity: cap, pct: pct === null ? null : Math.round(pct * 1000) / 1000, source: src, status: CAP_STATUS });
      if (pct !== null && pct >= WARN_PCT) warnings.push({ depot: d, headcount: hc, capacity: cap, occupancy_pct: Math.round(pct * 1000) / 1000, source: src, status: CAP_STATUS });
    });
    return { depots: depots, capacity: capacity, capacity_source: CAP_SOURCE, capacity_status: CAP_STATUS, warnings: warnings, total_headcount: Object.keys(head).reduce(function (s, k) { return s + head[k]; }, 0) };
  }

  /* ------------------------- UC-4 ------------------------- */
  function monthLabel(ymStr) {
    var p = String(ymStr).split("-"); if (p.length !== 2) return ymStr;
    var i = parseInt(p[1], 10); return (i >= 1 && i <= 12) ? (BLN[i - 1] + " " + p[0]) : ymStr;
  }
  function prevMonth(ymStr) {
    var p = ymStr.split("-"), y = parseInt(p[0], 10), m = parseInt(p[1], 10);
    if (m === 1) return (y - 1) + "-12"; return y + "-" + pad(m - 1);
  }
  function recordMonth(r) {
    var d = toDate(r.tarikh_masuk) || toDate(r.tarikh_tamat_reman_raw);
    return d ? ym(d) : "";
  }
  function availableMonths(records) {
    var s = {}; records.forEach(function (r) { var m = recordMonth(r); if (m) s[m] = 1; });
    return Object.keys(s).sort();
  }
  function isBebas(r) { var info = tindakanInfo(r.tindakan); return info.kod === "BEBAS" || info.kod === "BEBAS DENGAN AMARAN" || !!txt(r.tarikh_dibebaskan); }
  function remanDuration(r) {
    var s = toDate(r.tarikh_masuk), e = toDate(r.tarikh_tamat_reman_raw);
    return s && e ? daysBetween(e, s) + 1 : null;
  }
  function isUrgent(r, ref) {
    if (tindakanInfo(r.tindakan).status !== STATUS_BELUM) return false;
    var e = toDate(r.tarikh_tamat_reman_raw); if (!e) return false;
    return daysBetween(e, ref) <= 3;
  }
  function topCounts(counter, total, limit) {
    return Object.keys(counter).sort(function (a, b) { return counter[b] - counter[a]; }).slice(0, limit || 10)
      .map(function (name) { return { name: name, count: counter[name], pct: total ? Math.round(counter[name] / total * 1000) / 10 : 0 }; });
  }
  function aggregate(subset, ref) {
    var total = subset.length;
    var bebas = 0, muktamad = 0, belum = 0, semak = 0;
    var urgent = subset.filter(function (r) { return isUrgent(r, ref); }).length;
    var extended = subset.filter(function (r) { var d = remanDuration(r); return d !== null && d > 14 && d <= 90; }).length;
    var c = { jantina: {}, depot: {}, warganegara: {}, bangsa: {}, akta: {}, seksyen: {}, tindakan: {}, status: {}, pegawai: {}, umur: {} };
    var blankReman = 0, endBefore = 0, anomYear = 0, dur365 = 0;
    subset.forEach(function (r) {
      var info = tindakanInfo(r.tindakan);
      if (info.kod === "BEBAS" || info.kod === "BEBAS DENGAN AMARAN") bebas++;
      if (info.status === STATUS_MUKTAMAD) muktamad++;
      else if (info.status === STATUS_BELUM) belum++;
      else semak++;
      inc(c.jantina, txt(r.jantina) || "Tidak dinyatakan");
      inc(c.depot, txt(r.depot) || "Tidak dinyatakan");
      inc(c.warganegara, txt(r.warganegara) || "Tidak dinyatakan");
      inc(c.bangsa, txt(r.bangsa) || "Tidak dinyatakan");
      inc(c.akta, classifyActGroup(r.kesalahan));
      inc(c.seksyen, normSection(r.kesalahan));
      inc(c.tindakan, txt(r.tindakan) || "Tiada");
      inc(c.status, info.status);
      inc(c.pegawai, txt(r.nama_pegawai) || "(Tiada Pegawai)");
      inc(c.umur, ageBand4(r.umur));
      if (!txt(r.no_reman)) blankReman++;
      var s = toDate(r.tarikh_masuk), e = toDate(r.tarikh_tamat_reman_raw);
      if (s && e && e < s) endBefore++;
      if (e && e.getFullYear() > ref.getFullYear() + 1) anomYear++;
      if (s && e && ((daysBetween(e, s) + 1) > 365)) dur365++;
    });
    var officers = Object.keys(c.pegawai).filter(function (k) { return k !== "(Tiada Pegawai)"; });
    var avg = officers.length ? Math.round(total / officers.length * 10) / 10 : 0;
    var topOff = topCounts(c.pegawai, total, 1)[0] || { name: "-", count: 0 };
    return {
      total_reman: total, aktif: belum, bebas: bebas, muktamad: muktamad, belum_muktamad: belum,
      perlu_semakan: semak, status_tindakan: topCounts(c.status, total),
      urgent_atau_tertunggak: urgent, tempoh_lebih_14_hari: extended,
      jantina: topCounts(c.jantina, total), depot: topCounts(c.depot, total),
      warganegara: topCounts(c.warganegara, total, 15), bangsa: topCounts(c.bangsa, total, 15),
      akta: topCounts(c.akta, total), top_seksyen: topCounts(c.seksyen, total),
      tindakan: topCounts(c.tindakan, total), kumpulan_umur: topCounts(c.umur, total),
      pegawai: {
        jumlah_pegawai_aktif: officers.length, purata_kes_per_pegawai: avg,
        beban_tertinggi: { name: topOff.name, count: topOff.count }, senarai: topCounts(c.pegawai, total, 15)
      },
      kualiti_data: {
        nombor_reman_kosong: blankReman, tarikh_tamat_sebelum_masuk: endBefore,
        tahun_tamat_janggal: anomYear, tempoh_lebih_365_hari: dur365, tindakan_perlu_semakan: semak
      }
    };
  }
  function inc(o, k) { o[k] = (o[k] || 0) + 1; }
  function pctDelta(cur, prev) { return prev === 0 ? null : Math.round((cur - prev) / prev * 1000) / 10; }
  function counterMap(items) { var m = {}; items.forEach(function (i) { m[i.name] = i.count; }); return m; }
  function computeMom(cur, prev, prevYm) {
    var cd = counterMap(cur.depot), pd = counterMap(prev.depot);
    var depotDeltas = Object.keys(Object.assign({}, cd, pd)).sort().map(function (n) {
      var c = cd[n] || 0, p = pd[n] || 0; return { name: n, current: c, previous: p, delta: c - p, pct_change: pctDelta(c, p) };
    });
    return {
      prev_month: prevYm, prev_month_label: monthLabel(prevYm), prev_total_reman: prev.total_reman,
      total_delta: cur.total_reman - prev.total_reman, total_pct_change: pctDelta(cur.total_reman, prev.total_reman),
      urgent_delta: cur.urgent_atau_tertunggak - prev.urgent_atau_tertunggak, depots: depotDeltas
    };
  }
  function ruleInsights(monthYm, kpis, mom) {
    var out = [], total = kpis.total_reman;
    if (total === 0) return out;
    var pct = mom.total_pct_change, delta = mom.total_delta;
    if (pct !== null && pct >= 25 && delta > 0) out.push({ code: "MOM_RISE", severity: "tinggi", title: "Kenaikan ketara kemasukan reman", detail: "Jumlah kes meningkat " + pct + "% (+" + delta + " kes) berbanding " + mom.prev_month_label + " (" + mom.prev_total_reman + " -> " + total + ").", metric_value: pct });
    else if (pct !== null && pct <= -25 && delta < 0) out.push({ code: "MOM_DROP", severity: "info", title: "Penurunan ketara kemasukan reman", detail: "Jumlah kes menurun " + Math.abs(pct) + "% (" + delta + " kes) berbanding " + mom.prev_month_label + " (" + mom.prev_total_reman + " -> " + total + ").", metric_value: pct });
    mom.depots.forEach(function (d) { if (d.pct_change !== null && d.pct_change >= 20 && d.current >= 10) out.push({ code: "DEPOT_SURGE", severity: "tinggi", title: "Tekanan kemasukan di Depot " + d.name, detail: "Depot " + d.name + " mencatat kenaikan " + d.pct_change + "% (+" + d.delta + " kes: " + d.previous + " -> " + d.current + ").", metric_value: d.current }); });
    if (kpis.akta.length) out.push({ code: "TOP_ACT", severity: "sederhana", title: "Kategori kesalahan tertinggi: " + kpis.akta[0].name, detail: "Menyumbang " + kpis.akta[0].count + " daripada " + total + " kes (" + kpis.akta[0].pct + "%).", metric_value: kpis.akta[0].pct });
    if (kpis.warganegara.length) out.push({ code: "TOP_NATIONALITY", severity: "info", title: "Warganegara dominan: " + kpis.warganegara[0].name, detail: kpis.warganegara[0].count + " kes (" + kpis.warganegara[0].pct + "%) daripada keseluruhan reman bulan ini.", metric_value: kpis.warganegara[0].pct });
    if (kpis.urgent_atau_tertunggak > 0) { var up2 = Math.round(kpis.urgent_atau_tertunggak / total * 1000) / 10; out.push({ code: "URGENT_EXPOSURE", severity: up2 >= 25 ? "kritikal" : "tinggi", title: "Kes tamat reman <= 3 hari / tertunggak", detail: kpis.urgent_atau_tertunggak + " kes belum muktamad (" + up2 + "% daripada kohort bulan) memerlukan tindakan segera.", metric_value: kpis.urgent_atau_tertunggak }); }
    var dq = kpis.kualiti_data, dqIssues = dq.nombor_reman_kosong + dq.tarikh_tamat_sebelum_masuk + dq.tahun_tamat_janggal + (dq.tempoh_lebih_365_hari || 0) + (dq.tindakan_perlu_semakan || 0);
    if (dqIssues > 0) out.push({ code: "DATA_QUALITY", severity: "sederhana", title: "Isu kualiti data dikesan dalam kohort bulan ini", detail: "No. Reman kosong: " + dq.nombor_reman_kosong + ", tamat sebelum masuk: " + dq.tarikh_tamat_sebelum_masuk + ", tahun tamat janggal: " + dq.tahun_tamat_janggal + ", tempoh > 365 hari: " + (dq.tempoh_lebih_365_hari || 0) + ", Tindakan perlu semakan: " + (dq.tindakan_perlu_semakan || 0) + ".", metric_value: dqIssues });
    return out;
  }
  function buildInfographics(subset) {
    var warga = {}, cross = {};
    subset.forEach(function (r) {
      var nat = txt(r.warganegara) || "Tidak dinyatakan";
      var act = classifyActGroup(r.kesalahan);
      inc(warga, nat); cross[nat] = cross[nat] || {}; inc(cross[nat], act);
    });
    var topNats = Object.keys(warga).sort(function (a, b) { return warga[b] - warga[a]; }).slice(0, 6);
    var actGroups = {};
    subset.forEach(function (r) { actGroups[classifyActGroup(r.kesalahan)] = 1; });
    var groups = Object.keys(actGroups).sort();
    if (!groups.length) groups = ["Lain-lain / Tidak Jelas"];
    var rows = topNats.map(function (nat) {
      var byAct = {}, sum = 0; groups.forEach(function (a) { var v = (cross[nat] || {})[a] || 0; byAct[a] = v; sum += v; });
      return { warganegara: nat, jumlah: sum, mengikut_akta: byAct };
    });
    return {
      pecahan_warganegara: topCounts(warga, subset.length, 10),
      kesalahan_setiap_warganegara: { akta_groups: groups, rows: rows },
      sebab_lebih_14_hari: { field_available: false, nota: "Kolum sebab_lebih_14_hari tiada dalam dataset semasa; tiada nilai direka.", pecahan: [] }
    };
  }
  function buildNarrative(p) {
    var L = p.month_label, k = p.kpis, mom = p.mom, total = k.total_reman;
    if (total === 0) return "Tiada rekod kemasukan atau kes reman baharu direkodkan bagi tempoh " + L + ". Bulan sebelumnya (" + mom.prev_month_label + ") mencatat " + mom.prev_total_reman + " kes. Sila pastikan data daftar reman telah dimuat naik sebelum menjana laporan akhir.";
    var pct = mom.total_pct_change, delta = mom.total_delta, trend;
    if (pct === null) trend = "tiada rekod perbandingan bagi " + mom.prev_month_label + " (" + mom.prev_total_reman + " kes)";
    else if (delta > 0) trend = "meningkat sebanyak " + pct + "% (+" + delta + " kes) berbanding " + mom.prev_month_label + " (" + mom.prev_total_reman + " kes)";
    else if (delta < 0) trend = "menurun sebanyak " + Math.abs(pct) + "% (" + delta + " kes) berbanding " + mom.prev_month_label + " (" + mom.prev_total_reman + " kes)";
    else trend = "kekal sama berbanding " + mom.prev_month_label + " (" + mom.prev_total_reman + " kes)";
    var p1 = "Bagi tempoh " + L + ", sebanyak " + total + " rekod tahanan reman direkodkan, " + trend + ". Daripada jumlah tersebut, " + k.muktamad + " kes telah muktamad, " + k.aktif + " kes masih belum muktamad, " + k.bebas + " kes berstatus Bebas, dan " + (k.perlu_semakan || 0) + " kes perlu semakan data.";
    var depotTxt = k.depot.slice(0, 3).map(function (d) { return "Depot " + d.name + " sebanyak " + d.count + " kes (" + d.pct + "%)"; }).join(", ") || "tiada pecahan depot";
    var natTxt = k.warganegara.length ? (k.warganegara[0].name + " (" + k.warganegara[0].count + " kes, " + k.warganegara[0].pct + "%)") : "tidak dinyatakan";
    var actTxt = k.akta.length ? (k.akta[0].name + " (" + k.akta[0].count + " kes, " + k.akta[0].pct + "%)") : "tidak dinyatakan";
    var secTxt = k.top_seksyen.length ? (" dengan seksyen paling kerap ialah " + k.top_seksyen[0].name + " (" + k.top_seksyen[0].count + " kes)") : "";
    var p2 = "Mengikut pecahan lokasi, taburan kes merangkumi " + depotTxt + ". Kumpulan warganegara tertinggi ialah " + natTxt + ", manakala kategori kesalahan utama ialah " + actTxt + secTxt + ".";
    var peg = k.pegawai, topOff = peg.beban_tertinggi;
    var p3 = "Dari sudut pemantauan kes (UC-2), terdapat " + k.urgent_atau_tertunggak + " kes belum muktamad yang tamat tempoh dalam 3 hari atau sudah tertunggak, serta " + k.tempoh_lebih_14_hari + " kes melebihi tempoh 14 hari. Seramai " + peg.jumlah_pegawai_aktif + " pegawai aktif mengendalikan purata " + peg.purata_kes_per_pegawai + " kes seorang, dengan beban tertinggi oleh " + topOff.name + " (" + topOff.count + " kes).";
    var dq = k.kualiti_data, notes = [];
    if (dq.nombor_reman_kosong > 0) notes.push(dq.nombor_reman_kosong + " rekod tanpa No. Reman");
    if (dq.tarikh_tamat_sebelum_masuk > 0) notes.push(dq.tarikh_tamat_sebelum_masuk + " rekod tarikh tamat sebelum tarikh masuk");
    if (dq.tahun_tamat_janggal > 0) notes.push(dq.tahun_tamat_janggal + " rekod tahun tamat janggal");
    if ((dq.tempoh_lebih_365_hari || 0) > 0) notes.push(dq.tempoh_lebih_365_hari + " rekod tempoh reman melebihi 365 hari");
    if ((dq.tindakan_perlu_semakan || 0) > 0) notes.push(dq.tindakan_perlu_semakan + " rekod dengan nilai Tindakan perlu semakan data");
    var dqTxt = notes.length ? ("Semakan kualiti data mengesan " + notes.join(", ") + " yang perlu disahkan oleh pegawai data. ") : "Tiada anomali kritikal kualiti data dikesan bagi kohort bulan ini. ";
    var topIns = p.insights.length ? p.insights[0].title : "Pemantauan rutin diteruskan";
    var p4 = dqTxt + "Keutamaan tindakan operasi bulan seterusnya tertumpu kepada: " + topIns + ".";
    return [p1, p2, p3, p4].join("\n\n");
  }
  function monthly(records, monthYm) {
    var ref = today();
    var months = availableMonths(records);
    var target = monthYm || (months.length ? months[months.length - 1] : ym(ref));
    var prevYm = prevMonth(target);
    var cur = records.filter(function (r) { return recordMonth(r) === target; });
    var prev = records.filter(function (r) { return recordMonth(r) === prevYm; });
    var curK = aggregate(cur, ref), prevK = aggregate(prev, ref);
    var mom = computeMom(curK, prevK, prevYm);
    var insights = ruleInsights(target, curK, mom);
    var rayuan = cur.filter(function (r) { return isDnaRayuan(r.catatan, r.surat_rayuan); }).length;
    var depots = {};
    cur.concat(prev).forEach(function (r) { var d = txt(r.depot) || "Tidak dinyatakan"; depots[d] = 1; });
    var payload = {
      schema_version: "1.0", phase: "phase1_kpi", reference_date: iso(ref),
      month: target, month_label: monthLabel(target), available_months: months,
      kpis: curK, mom: mom, insights: insights, infographics: buildInfographics(cur),
      uc2_summary: { integrated: false, source: "browser_client", nota: "Kiraan di sisi pelanggan (browser).", kes_mendesak_atau_tertunggak: curK.urgent_atau_tertunggak, kes_reman_lebih_14_hari: curK.tempoh_lebih_14_hari, kes_rayuan_aktif: rayuan },
      uc3_forecast: { integrated: false, source: "browser_client", anggaran_kemasukan_bulanan_depot: {} }
    };
    var narrative = buildNarrative(payload);
    return {
      month: target, month_label: monthLabel(target), status: "draft", reviewed_by: "", reviewed_at: "",
      narrative_mode: "deterministic_fallback", provider: "template_engine",
      narrative_text: narrative, kpi_payload: payload,
      numeric_guard: { passed: true, checked_count: 0, untraced_numbers: [] }
    };
  }

  return {
    STORAGE_KEY: STORAGE_KEY,
    readRecords: readRecords,
    enrich: enrich,
    summary: summary,
    worklist: worklist,
    datasetRules: datasetRules,
    forecastDashboard: forecastDashboard,
    availableMonths: availableMonths,
    monthLabel: monthLabel,
    monthly: monthly,
    capacitySource: function () { return { source: CAP_SOURCE, status: CAP_STATUS }; }
  };
})();
