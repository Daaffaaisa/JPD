/* ==========================================================================
   Just Press Download — Promotional Website Interactions, Transitions & i18n
   ========================================================================== */

(function () {
  'use strict';

  const SITE_CONFIG = {
    githubRepo: 'Daaffaaisa/JPD',
    fallbackVersion: 'v1.0.0',
    assetPattern: /JustPressDownload-Setup-.*\.exe$/i,
  };

  const prefersReduced =
    window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ------------------------------------------------------------------------
     Portfolio-Inspired Page Transition & Reveal Controller
     ------------------------------------------------------------------------ */
  document.body.classList.add('js-transitions');

  function revealPage() {
    document.body.classList.remove('page-leaving');
    if (prefersReduced) {
      document.body.classList.add('page-ready');
      return;
    }
    // 100ms dark breath beat matching daffakporto.vercel.app route mount
    setTimeout(() => {
      document.body.classList.add('page-ready');
      handleReturnScroll();
    }, 100);
  }

  function handleReturnScroll() {
    let targetHash = '';
    try {
      targetHash = sessionStorage.getItem('jpd-scroll-target') || '';
      if (targetHash) sessionStorage.removeItem('jpd-scroll-target');
    } catch {}
    if (!targetHash && location.hash) targetHash = location.hash;
    if (targetHash && targetHash !== '#top') {
      const target = document.querySelector(targetHash);
      if (target) {
        setTimeout(() => {
          target.scrollIntoView({ behavior: prefersReduced ? 'auto' : 'smooth' });
        }, 120);
      }
    }
  }

  // Ensure bfcache (browser Back/Forward) never gets stuck behind curtain
  window.addEventListener('pageshow', (e) => {
    if (e.persisted) {
      document.body.classList.remove('page-leaving');
      document.body.classList.add('page-ready');
    }
  });

  // Intercept internal multi-page navigations (index.html <-> privacy.html)
  document.addEventListener('click', (e) => {
    const link = e.target.closest('a[href]');
    if (!link) return;
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || link.target === '_blank') return;

    const rawHref = link.getAttribute('href') || '';
    if (!rawHref || rawHref.startsWith('http://') || rawHref.startsWith('https://') || rawHref.startsWith('mailto:')) {
      return;
    }

    // Same-page hash navigation: smooth scroll cleanly
    if (rawHref.startsWith('#')) {
      const target = document.querySelector(rawHref);
      if (target) {
        e.preventDefault();
        target.scrollIntoView({ behavior: prefersReduced ? 'auto' : 'smooth' });
        history.replaceState(null, '', rawHref);
      }
      return;
    }

    // Cross-page internal link (e.g. ./privacy.html, /privacy, or ./index.html#security)
    const isInternalPage =
      rawHref.includes('.html') ||
      rawHref === '/' ||
      rawHref === '/privacy' ||
      rawHref.startsWith('/#');
    if (isInternalPage) {
      e.preventDefault();
      const [filePart, hashPart] = rawHref.split('#');
      if (hashPart) {
        try { sessionStorage.setItem('jpd-scroll-target', '#' + hashPart); } catch {}
      }
      if (prefersReduced) {
        window.location.href = filePart || '/';
        return;
      }
      document.body.classList.add('page-leaving');
      setTimeout(() => {
        window.location.href = filePart || '/';
      }, 165);
    }
  });

  // Single-observer Framer-Motion-style bidirectional whileInView (once: false):
  // Elements enter ~85px inside the bottom edge (scroll down) and ~75px below the top navbar (scroll up),
  // fading out smoothly when leaving either edge so BOTH scroll-down and scroll-up always visibly animate.
  function initScrollReveals() {
    const targets = Array.from(document.querySelectorAll('.reveal-block, .reveal-card'));
    if (!targets.length) return;
    if (prefersReduced || !('IntersectionObserver' in window)) {
      targets.forEach((el) => el.classList.add('in-view'));
      return;
    }

    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          const el = entry.target;
          if (entry.isIntersecting) {
            el.classList.add('in-view');
          } else {
            // Determine whether element exited above the top band or below the bottom band
            const mid = entry.boundingClientRect.top + entry.boundingClientRect.height * 0.5;
            el.setAttribute('data-exit', mid < window.innerHeight * 0.5 ? 'top' : 'bottom');
            el.classList.remove('in-view');
          }
        });
      },
      { rootMargin: '-75px 0px -85px 0px', threshold: 0.01 }
    );

    targets.forEach((el) => observer.observe(el));

    // Guarantee bottom-most footer / download cards always reveal when user reaches page bottom
    window.addEventListener(
      'scroll',
      () => {
        const atBottom = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 24;
        if (atBottom) {
          targets.forEach((el) => {
            const r = el.getBoundingClientRect();
            if (r.top < window.innerHeight && r.bottom > 0) {
              el.classList.add('in-view');
            }
          });
        }
      },
      { passive: true }
    );

    // Infinite bidirectional replay for the Hero section (text + showcase container)
    const heroSection = document.querySelector('.hero');
    if (heroSection) {
      const heroObserver = new IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            if (!entry.isIntersecting && entry.boundingClientRect.bottom < 80) {
              document.body.classList.add('hero-offscreen');
            } else if (entry.isIntersecting) {
              document.body.classList.remove('hero-offscreen');
            }
          });
        },
        { rootMargin: '-75px 0px 0px 0px', threshold: 0.01 }
      );
      setTimeout(() => heroObserver.observe(heroSection), 950);
    }
  }

  // Floating bottom-right quick nav: hides while scrolling, returns 150ms after stop
  function initFloatingNav() {
    const floatNav = document.querySelector('.float-nav');
    if (!floatNav) return;

    let lastY = window.scrollY;
    let settleTimer = null;
    const links = Array.from(floatNav.querySelectorAll('a[href^="#"]'));
    const sections = links
      .map((a) => ({ a, el: document.querySelector(a.getAttribute('href')) }))
      .filter((item) => item.el);

    function updateActive() {
      const marker = window.scrollY + window.innerHeight * 0.35;
      let active = sections[0];
      for (const s of sections) {
        if (s.el.offsetTop <= marker) active = s;
      }
      links.forEach((a) => a.classList.toggle('active', active && a === active.a));
    }

    window.addEventListener(
      'scroll',
      () => {
        const curY = window.scrollY;
        if (Math.abs(curY - lastY) > 5) {
          floatNav.classList.add('is-scrolling');
        }
        lastY = curY;
        clearTimeout(settleTimer);
        settleTimer = setTimeout(() => {
          floatNav.classList.remove('is-scrolling');
          updateActive();
        }, 150);
      },
      { passive: true }
    );
    updateActive();
  }

  /* ------------------------------------------------------------------------
     Bilingual Copy (EN / ID)
     ------------------------------------------------------------------------ */
  const I18N = {
    en: {
      'nav.features': 'Features',
      'nav.security': 'Security',
      'nav.extensions': 'Extensions',
      'nav.install': 'Install',
      'nav.privacy': 'Privacy',
      'nav.download': 'Download',

      'hero.eyebrow': 'MIT Open Source · Windows 10 / 11 · Zero Telemetry',
      'hero.title': 'Parallel speed.<br/>Local-first security.',
      'hero.lead': 'Just Press Download splits large files into up to 32 concurrent HTTP Range streams, resumes cleanly after crashes, integrates with five browsers, and warns you before risky payloads touch disk.',
      'hero.cta.download': 'Download Windows Installer (.exe)',
      'hero.cta.source': 'View on GitHub',
      'hero.meta.installer': 'Under 100 MB App (~32 MB Setup) · No Admin Required',
      'hero.meta.idle': 'Tray Idle: 0% CPU · 2.6 MB RAM',
      'hero.meta.browsers': 'Chrome · Edge · Brave · Firefox · Opera',

      'showcase.tab.main': 'Main window',
      'showcase.tab.progress': '32 streams',
      'showcase.tab.settings': 'Settings',
      'showcase.tab.hard': 'Security alert',
      'showcase.speed': 'Download speed',
      'showcase.running': 'Running',
      'showcase.queued': 'Queued',
      'showcase.files': 'Files',
      'showcase.cap.main': 'Dark liquid-glass desktop workspace with live throughput graph and inline inspector.',
      'showcase.cap.progress': 'Per-connection segment progress up to 32 parallel HTTP Range streams.',
      'showcase.cap.settings': 'Native EN/ID UI, Reduce Motion, Opaque Mode, and local IPC health status.',
      'showcase.cap.hard': 'Hard-tier amber warning for disguised double extensions (.pdf.exe) with 2-step confirmation.',

      'metric.1.label': 'Max Parallel Streams',
      'metric.1.desc': 'HTTP Range segmentation with atomic reassembly & automatic single-stream fallback.',
      'metric.2.label': 'Total App Size',
      'metric.2.desc': 'Compact under-100 MB install (~32 MB setup) with zero Electron or Chromium runtime bloat.',
      'metric.3.label': 'Idle Tray Usage',
      'metric.3.desc': '0% CPU and ~2.6 MB RAM while minimized to Windows system tray—always ready, never heavy.',
      'metric.4.label': 'Browser Integrations',
      'metric.4.desc': 'Single-source MV3 extension for Chrome, Edge, Brave, Firefox 142+, and Opera.',
      'metric.5.label': 'External Telemetry',
      'metric.5.desc': 'Zero analytics, zero tracking servers. Everything stays locally on your Windows PC.',

      'feat.eyebrow': 'Engine & Craft',
      'feat.title': 'Built for heavy transfers, without legacy bloat.',
      'feat.lead': 'Modern Win32 High-DPI dark glass meets an engineered multi-part transfer core, featherweight idle tray footprint, and CLI.',
      'feat.engine.tag': 'HTTP Range Core',
      'feat.engine.title': '32-stream parallel acceleration & crash-safe resume',
      'feat.engine.desc': 'Validates ETag and Last-Modified headers before resuming interrupted fragments. Falls back cleanly when servers omit Accept-Ranges.',
      'feat.engine.demo': 'Live segment completion',
      'feat.sched.tag': 'Featherweight Tray',
      'feat.sched.title': 'Under 100 MB installed. 0% CPU & 2.6 MB RAM in tray.',
      'feat.sched.desc': 'Built natively on Python + Win32 without bundling Chromium. Minimizes cleanly to the system tray with a central 1–5 slot scheduler ready on standby.',
      'feat.fp.cpu': 'Idle CPU',
      'feat.fp.ram': 'Idle RAM',
      'feat.fp.disk': 'App Size',
      'feat.cli.tag': 'Power Tools',
      'feat.cli.title': 'Streaming media & jpd-cli included',
      'feat.cli.desc': 'Capture HLS/DASH and yt-dlp streams (with optional one-click FFmpeg setup in the installer), or trigger parallel downloads straight from your terminal.',
      'feat.ui.tag': 'Accessibility & Speed',
      'feat.ui.title': 'Keyboard-first, bilingual, and crisp at 150% DPI',
      'feat.ui.desc': 'Native Win32 DWM dark titlebars, English & Indonesian UI, Reduced Motion, and Opaque Mode for low-distraction focus.',
      'feat.kbd.new': 'Add URL dialog',
      'feat.kbd.toggle': 'Start / Pause / Retry',
      'feat.kbd.settings': 'Open Settings',
      'feat.kbd.open': 'Open file / Details',

      'sec.eyebrow': 'Defense-in-Depth',
      'sec.title': 'Catch disguised payloads before they run.',
      'sec.lead': 'Most download managers blindly save whatever link you click. JPD inspects extensions, writes Windows Mark of the Web, and locks down its local IPC.',
      'sec.tab.info': 'Info tier (.exe / .msi)',
      'sec.tab.hard': 'Hard tier (.pdf.exe / .ps1)',
      'sec.info.banner': 'Executable program detected (.msi / .exe). Subtle single-line notice shown without interrupting normal workflows.',
      'sec.info.p1': 'Applies to common installers and binaries: .exe, .msi, .msix, .dll, .jar.',
      'sec.info.p2': 'Keeps your primary download action one click away while reminding you to verify the publisher.',
      'sec.info.p3': 'Automatically tags the saved file with NTFS Mark of the Web (:Zone.Identifier).',
      'sec.hard.banner': 'Double extension (.pdf.exe), script (.ps1, .bat, .vbs, .hta, .lnk), or RTLO/bidi trick detected. Never auto-started silently.',
      'sec.hard.p1': 'Displays an amber warning banner and blocks silent auto-start.',
      'sec.hard.p2': 'Requires explicit 2-step armed confirmation (“Download anyway” / “Open anyway”).',
      'sec.hard.p3': 'Detects Unicode RTLO spoofing and trailing dot/space filename disguises.',
      'sec.p1.tag': 'Windows NTFS',
      'sec.p1.title': 'Sanitized Mark of the Web',
      'sec.p1.desc': 'Writes :Zone.Identifier with host and referrer sanitized—stripping query strings and temporary credentials so tokens never leak to disk metadata.',
      'sec.p2.tag': 'Loopback Security',
      'sec.p2.title': 'Authenticated Local IPC',
      'sec.p2.desc': 'Binds 127.0.0.1:19900 with SO_EXCLUSIVEADDRUSE, per-browser X-JPD-Token HMAC auth, /api/ping?nonce handshake, and strict extension allowlisting.',
      'sec.p3.tag': 'Zero Tracking',
      'sec.p3.title': 'Local-Only by Architecture',
      'sec.p3.desc': 'Zero external servers, zero analytics, and zero background cookie scraping. Read our transparent data-flow table in the Privacy Policy.',
      'sec.p3.link': 'Read Privacy Policy →',

      'ext.eyebrow': 'Multi-Browser Companion',
      'ext.title': 'Two MV3 editions. One clean codebase.',
      'ext.lead': 'Choose the Full Edition for floating video capture, or the minimal-permission Store-Safe Edition designed for official browser web stores.',
      'ext.full.badge': 'Direct / GitHub',
      'ext.full.title': 'Full Edition',
      'ext.full.desc': 'Complete browser interception and in-page video detection for power users.',
      'ext.full.i1': 'Automatic download interception & right-click “Download with JPD” menu',
      'ext.full.i2': 'Floating in-page <video> download button & local tab media URL detector',
      'ext.full.i3': 'Detected URLs remain strictly in local browser memory until you click download',
      'ext.full.i4': 'Optional per-site login cookies only after clicking “Include login for this site”',
      'ext.store.badge': 'Minimal Permissions',
      'ext.store.title': 'Store-Safe Edition',
      'ext.store.desc': 'Built for Chrome Web Store and Firefox Add-ons (AMO) strict review policies.',
      'ext.store.i1': 'Zero <all_urls> content scripts and zero webRequest sniffers',
      'ext.store.i2': 'Uses only downloads, contextMenus, activeTab, storage, notifications, nativeMessaging',
      'ext.store.i3': 'Zero cookie access by default—opt-in per-origin permission via explicit click gesture',
      'ext.store.i4': 'Firefox 142+ compliant with built-in Mozilla data_collection_permissions declaration',

      'dl.eyebrow': 'Get Just Press Download',
      'dl.title': 'One-click Windows installer or build from source.',
      'dl.lead': 'Clean per-user Inno Setup installer—no Administrator rights needed, zero adware, and full MIT source code.',
      'dl.box1.title': 'Option A — Windows Installer (.exe)',
      'dl.box1.s1': 'Download JustPressDownload-Setup-1.0.0.exe (~32 MB, Windows 10 / 11 x64).',
      'dl.box1.s2': 'Run the per-user wizard (no Admin UAC prompt required): pick your language, download folder, browser integration, and optional FFmpeg.',
      'dl.box1.s3': 'Launch Just Press Download directly from the Start Menu—Native Messaging host is registered automatically.',
      'dl.box1.btn': 'Download JustPressDownload-Setup-1.0.0.exe',
      'dl.smartscreen': '<strong>Windows SmartScreen note:</strong> Prebuilt open-source installers are currently unsigned, so SmartScreen may show “Unknown publisher” until code signing is enabled. Always verify the SHA-256 checksum or build from source.',
      'dl.verify.label': 'Verify installer SHA-256 in PowerShell',
      'dl.box2.title': 'Option B — Run from Source & Extensions',
      'dl.src.label': 'Launch desktop app (Python 3.14+)',
      'dl.ext.label': 'Build & register browser extensions',
      'dl.req.note': 'Installs cleanly to %LOCALAPPDATA%\\Programs\\JustPressDownload with full Windows uninstall support. Firefox requires v142.0+.',

      'footer.license': 'Just Press Download · Released under the MIT License.',
      'footer.privacy': 'Privacy Policy',
      'footer.security': 'Security Model',
      'footer.install': 'Download',

      'priv.eyebrow': 'Privacy Policy · Effective 2026-12-03',
      'priv.title': 'Local-Only Processing. Zero External Servers.',
      'priv.lead': 'Just Press Download (JPD) and the JPD Integration Module browser extension operate strictly on your own Windows computer. Zero bytes of browsing history, analytics, or credentials are sent to any developer or third-party server.',
      'priv.back': '← Back to Home',
      'priv.s1.title': '1. Prominent Disclosure',
      'priv.s1.p1': 'When you download a supported file or click “Download with JPD”, the browser extension sends the download URL and minimal request metadata exclusively to the Just Press Download desktop app running on your own machine via 127.0.0.1 loopback IPC or Native Messaging stdio.',
      'priv.s1.p2': 'Session cookies are never read by default. Per-origin cookies are accessed only if you explicitly click “Include login for this site” in the popup and approve your browser’s native permission dialog for that single site—and can be revoked in one click.',
      'priv.s2.title': '2. Data Flow Table',
      'priv.s3.title': '3. Local Security & Data Deletion',
      'priv.s3.p1': 'Loopback requests to http://127.0.0.1:19900 reject cross-origin callers (no CORS wildcard, no PNA allowance) and require a per-installation HMAC token (X-JPD-Token) issued only over OS Native Messaging to allowlisted extension IDs. Logs and NTFS Zone.Identifier metadata strip query strings and tokens.',
      'priv.s3.p2': 'All settings, download history, and saved files live locally in %LOCALAPPDATA%\\JustPressDownload and your chosen download folders. Uninstalling the extension and deleting that folder permanently removes all stored data.',
    },
    id: {
      'nav.features': 'Fitur',
      'nav.security': 'Keamanan',
      'nav.extensions': 'Ekstensi',
      'nav.install': 'Pasang',
      'nav.privacy': 'Privasi',
      'nav.download': 'Unduh',

      'hero.eyebrow': 'Open Source MIT · Windows 10 / 11 · Nol Telemetri',
      'hero.title': 'Unduh paralel cepat.<br/>Aman & lokal sepenuhnya.',
      'hero.lead': 'Just Press Download memecah berkas besar hingga 32 koneksi HTTP Range paralel, lanjutkan unduhan tanpa rusak saat macet, terintegrasi ke lima browser, dan memperingatkan berkas berisiko sebelum dijalankan.',
      'hero.cta.download': 'Unduh Installer Windows (.exe)',
      'hero.cta.source': 'Lihat di GitHub',
      'hero.meta.installer': 'Ukuran App < 100 MB (~32 MB Setup) · Tanpa Hak Admin',
      'hero.meta.idle': 'Idle Tray: 0% CPU · 2.6 MB RAM',
      'hero.meta.browsers': 'Chrome · Edge · Brave · Firefox · Opera',

      'showcase.tab.main': 'Jendela utama',
      'showcase.tab.progress': '32 koneksi',
      'showcase.tab.settings': 'Pengaturan',
      'showcase.tab.hard': 'Peringatan aman',
      'showcase.speed': 'Kecepatan unduh',
      'showcase.running': 'Aktif',
      'showcase.queued': 'Antre',
      'showcase.files': 'Berkas',
      'showcase.cap.main': 'Antarmuka gelap liquid-glass dengan grafik kecepatan langsung dan panel detail.',
      'showcase.cap.progress': 'Pantau progres tiap segmen hingga 32 koneksi HTTP Range paralel.',
      'showcase.cap.settings': 'UI bilingual EN/ID, Reduce Motion, Opaque Mode, serta status IPC lokal.',
      'showcase.cap.hard': 'Peringatan amber tingkat tinggi untuk ekstensi ganda (.pdf.exe) dengan konfirmasi 2 langkah.',

      'metric.1.label': 'Koneksi Paralel Maks',
      'metric.1.desc': 'Segmentasi HTTP Range dengan perakitan atomik & fallback otomatis 1 aliran.',
      'metric.2.label': 'Total Ukuran App',
      'metric.2.desc': 'Ringkas di bawah 100 MB terpasang (~32 MB installer), bebas bloat Electron/Chromium.',
      'metric.3.label': 'Idle di System Tray',
      'metric.3.desc': 'Konsumsi 0% CPU dan cuma ~2.6 MB RAM saat standby di tray—siap tangkap unduhan tanpa membebani PC.',
      'metric.4.label': 'Integrasi Browser',
      'metric.4.desc': 'Ekstensi MV3 satu basis kode untuk Chrome, Edge, Brave, Firefox 142+, dan Opera.',
      'metric.5.label': 'Telemetri Eksternal',
      'metric.5.desc': 'Nol analitik, nol server pelacak. Semua data tetap lokal di PC Windows-mu.',

      'feat.eyebrow': 'Mesin & Desain',
      'feat.title': 'Dirancang untuk unduhan berat, tanpa bloatware.',
      'feat.lead': 'Antarmuka gelap Win32 High-DPI berpadu dengan mesin multi-bagian, konsumsi tray super ringan, dan CLI bawaan.',
      'feat.engine.tag': 'Mesin HTTP Range',
      'feat.engine.title': 'Akselerasi 32 aliran paralel & jeda tahan macet',
      'feat.engine.desc': 'Memvalidasi header ETag dan Last-Modified sebelum melanjutkan fragmen yang terputus. Otomatis beralih ke single-stream jika server tidak mendukung Range.',
      'feat.engine.demo': 'Simulasi penyelesaian segmen',
      'feat.sched.tag': 'Super Ringan di Tray',
      'feat.sched.title': 'Di bawah 100 MB. Idle tray 0% CPU & 2.6 MB RAM.',
      'feat.sched.desc': 'Dibangun native tanpa membundel Chromium. Berjalan tenang di system tray lengkap dengan penjadwal slot terpusat (1–5 aktif) yang siap kapan saja.',
      'feat.fp.cpu': 'CPU Idle',
      'feat.fp.ram': 'RAM Idle',
      'feat.fp.disk': 'Ukuran App',
      'feat.cli.tag': 'Alat Power User',
      'feat.cli.title': 'Dukungan media stream & jpd-cli bawaan',
      'feat.cli.desc': 'Unduh stream HLS/DASH dan yt-dlp (dengan opsi pasang FFmpeg sekali klik di installer), atau jalankan unduhan paralel langsung dari terminal.',
      'feat.ui.tag': 'Aksesibilitas & Cepat',
      'feat.ui.title': 'Ramah keyboard, bilingual, dan tajam di 150% DPI',
      'feat.ui.desc': 'Titlebar gelap DWM native Windows, bahasa Inggris & Indonesia, Reduced Motion, serta Opaque Mode bebas distraksi.',
      'feat.kbd.new': 'Buka dialog Tambah URL',
      'feat.kbd.toggle': 'Mulai / Jeda / Ulangi',
      'feat.kbd.settings': 'Buka Pengaturan',
      'feat.kbd.open': 'Buka berkas / Detail',

      'sec.eyebrow': 'Keamanan Berlapis',
      'sec.title': 'Deteksi berkas menyamar sebelum sempat dijalankan.',
      'sec.lead': 'Banyak download manager langsung menyimpan tautan tanpa memeriksa risiko. JPD memindai ekstensi, menulis Mark of the Web Windows, dan mengunci IPC lokal.',
      'sec.tab.info': 'Tingkat Info (.exe / .msi)',
      'sec.tab.hard': 'Tingkat Tinggi (.pdf.exe / .ps1)',
      'sec.info.banner': 'Program eksekusi terdeteksi (.msi / .exe). Pemberitahuan satu baris yang tenang tanpa menghambat alur kerja normal.',
      'sec.info.p1': 'Berlaku untuk installer dan biner umum: .exe, .msi, .msix, .dll, .jar.',
      'sec.info.p2': 'Tombol unduh utama tetap satu klik sembari mengingatkan untuk memverifikasi penerbit.',
      'sec.info.p3': 'Otomatis menandai berkas tersimpan dengan NTFS Mark of the Web (:Zone.Identifier).',
      'sec.hard.banner': 'Ekstensi ganda (.pdf.exe), skrip (.ps1, .bat, .vbs, .hta, .lnk), atau trik RTLO/bidi terdeteksi. Tidak pernah auto-start diam-diam.',
      'sec.hard.p1': 'Menampilkan banner peringatan amber dan memblokir pengunduhan otomatis.',
      'sec.hard.p2': 'Mewajibkan konfirmasi 2 langkah eksplisit (“Unduh tetap” / “Buka tetap”).',
      'sec.hard.p3': 'Mendeteksi penyamaran karakter Unicode RTLO serta titik/spasi di akhir nama berkas.',
      'sec.p1.tag': 'Windows NTFS',
      'sec.p1.title': 'Mark of the Web Tersanitasi',
      'sec.p1.desc': 'Menulis :Zone.Identifier dengan host & referrer bersih—membuang query string dan kredensial sementara agar token tidak pernah bocor ke metadata disk.',
      'sec.p2.tag': 'Keamanan Loopback',
      'sec.p2.title': 'IPC Lokal Terotentikasi',
      'sec.p2.desc': 'Mengikat 127.0.0.1:19900 dengan SO_EXCLUSIVEADDRUSE, token HMAC X-JPD-Token per-browser, handshake /api/ping?nonce, dan allowlist ekstensi ketat.',
      'sec.p3.tag': 'Nol Pelacakan',
      'sec.p3.title': 'Lokal Sepenuhnya Secara Arsitektur',
      'sec.p3.desc': 'Tanpa server eksternal, tanpa analitik, dan tanpa membaca cookie di latar belakang. Cek tabel alur data lengkap di Kebijakan Privasi.',
      'sec.p3.link': 'Baca Kebijakan Privasi →',

      'ext.eyebrow': 'Ekstensi Multi-Browser',
      'ext.title': 'Dua edisi MV3. Satu basis kode bersih.',
      'ext.lead': 'Pilih Full Edition untuk tombol tangkap video melayang, atau Store-Safe Edition berizin minimal untuk toko ekstensi resmi browser.',
      'ext.full.badge': 'Langsung / GitHub',
      'ext.full.title': 'Full Edition',
      'ext.full.desc': 'Intersepsi unduhan lengkap dan deteksi media video di halaman bagi pengguna mahir.',
      'ext.full.i1': 'Intersepsi unduhan otomatis & menu klik kanan “Download with JPD”',
      'ext.full.i2': 'Tombol melayang pada pemutar <video> & detektor URL media lokal per tab',
      'ext.full.i3': 'URL terdeteksi hanya tersimpan di memori browser lokal hingga kamu klik unduh',
      'ext.full.i4': 'Cookie login per-situs bersifat opsional—hanya aktif jika kamu klik “Sertakan login”',
      'ext.store.badge': 'Izin Minimal',
      'ext.store.title': 'Store-Safe Edition',
      'ext.store.desc': 'Dirancang khusus memenuhi kebijakan ketat Chrome Web Store & Firefox Add-ons (AMO).',
      'ext.store.i1': 'Nol content script <all_urls> dan nol sniffer webRequest',
      'ext.store.i2': 'Hanya memakai downloads, contextMenus, activeTab, storage, notifications, nativeMessaging',
      'ext.store.i3': 'Nol akses cookie secara default—izin per-origin hanya diminta saat kamu mengeklik',
      'ext.store.i4': 'Patuh deklarasi data_collection_permissions Mozilla untuk Firefox 142+',

      'dl.eyebrow': 'Dapatkan Just Press Download',
      'dl.title': 'Installer Windows sekali klik atau bangun dari source.',
      'dl.lead': 'Installer Inno Setup per-user yang bersih—tanpa butuh hak Administrator, nol adware, dan kode sumber MIT penuh.',
      'dl.box1.title': 'Opsi A — Installer Windows (.exe)',
      'dl.box1.s1': 'Unduh JustPressDownload-Setup-1.0.0.exe (~32 MB, Windows 10 / 11 x64).',
      'dl.box1.s2': 'Jalankan wizard per-user (tanpa prompt UAC Admin): pilih bahasa, folder unduhan, integrasi browser, dan FFmpeg opsional.',
      'dl.box1.s3': 'Buka Just Press Download langsung dari Start Menu—host Native Messaging terdaftar otomatis.',
      'dl.box1.btn': 'Unduh JustPressDownload-Setup-1.0.0.exe',
      'dl.smartscreen': '<strong>Catatan Windows SmartScreen:</strong> Installer open-source saat ini belum ditandatangani (unsigned), sehingga SmartScreen dapat menampilkan “Unknown publisher” sampai code signing aktif. Selalu verifikasi checksum SHA-256 atau bangun dari source.',
      'dl.verify.label': 'Verifikasi SHA-256 installer di PowerShell',
      'dl.box2.title': 'Opsi B — Jalankan dari Source & Ekstensi',
      'dl.src.label': 'Jalankan aplikasi desktop (Python 3.14+)',
      'dl.ext.label': 'Bangun & daftarkan ekstensi browser',
      'dl.req.note': 'Terpasang rapi di %LOCALAPPDATA%\\Programs\\JustPressDownload dengan uninstaller Windows penuh. Firefox memerlukan v142.0+.',

      'footer.license': 'Just Press Download · Dirilis di bawah Lisensi MIT.',
      'footer.privacy': 'Kebijakan Privasi',
      'footer.security': 'Model Keamanan',
      'footer.install': 'Unduh',

      'priv.eyebrow': 'Kebijakan Privasi · Berlaku 2026-12-03',
      'priv.title': 'Proses Lokal Sepenuhnya. Nol Server Eksternal.',
      'priv.lead': 'Just Press Download (JPD) dan ekstensi browser JPD Integration Module berjalan 100% lokal di komputer Windows milikmu. Nol byte riwayat penjelajahan, analitik, atau kredensial yang dikirim ke server pengembang maupun pihak ketiga.',
      'priv.back': '← Kembali ke Beranda',
      'priv.s1.title': '1. Ringkasan Transparansi',
      'priv.s1.p1': 'Saat kamu mengunduh berkas atau mengeklik “Download with JPD”, ekstensi browser mengirimkan URL unduhan dan metadata minimal secara eksklusif ke aplikasi desktop Just Press Download di komputermu sendiri melalui IPC loopback 127.0.0.1 atau pipa stdio Native Messaging.',
      'priv.s1.p2': 'Cookie sesi tidak pernah diakses secara default. Cookie untuk situs tertentu hanya dibaca jika kamu secara eksplisit mengeklik “Include login for this site” di popup dan menyetujui dialog izin browser untuk situs tersebut—dan bisa dicabut dalam satu klik.',
      'priv.s2.title': '2. Tabel Alur Data',
      'priv.s3.title': '3. Keamanan Lokal & Penghapusan Data',
      'priv.s3.p1': 'Komunikasi loopback http://127.0.0.1:19900 menolak permintaan lintas-origin (tanpa wildcard CORS, tanpa izin PNA) dan mewajibkan token HMAC per-instalasi (X-JPD-Token) yang diterbitkan hanya lewat OS Native Messaging untuk ID ekstensi terdaftar. Log dan metadata NTFS Zone.Identifier menyaring query string serta token.',
      'priv.s3.p2': 'Seluruh pengaturan, riwayat unduhan, dan berkas tersimpan lokal di %LOCALAPPDATA%\\JustPressDownload dan folder unduhan pilihanmu. Menghapus ekstensi beserta folder tersebut menghapus seluruh data secara permanen.',
    },
  };

  let currentLang = 'en';
  try {
    const saved = localStorage.getItem('jpd-site-lang');
    if (saved === 'en' || saved === 'id') {
      currentLang = saved;
    } else if ((navigator.language || '').toLowerCase().startsWith('id')) {
      currentLang = 'id';
    }
  } catch {}

  function applyLang(lang) {
    currentLang = lang;
    document.documentElement.lang = lang;
    try { localStorage.setItem('jpd-site-lang', lang); } catch {}
    const dict = I18N[lang] || I18N.en;

    document.querySelectorAll('[data-i18n]').forEach((el) => {
      const key = el.getAttribute('data-i18n');
      if (dict[key] !== undefined) el.textContent = dict[key];
    });
    document.querySelectorAll('[data-i18n-html]').forEach((el) => {
      const key = el.getAttribute('data-i18n-html');
      if (dict[key] !== undefined) el.innerHTML = dict[key];
    });
    document.querySelectorAll('.lang-btn').forEach((btn) => {
      btn.setAttribute('aria-pressed', String(btn.dataset.lang === lang));
    });

    updateShowcaseCaption(false);
    updateSecurityView(false);
    applyReleaseMetadata();
  }

  document.querySelectorAll('.lang-btn').forEach((btn) => {
    btn.addEventListener('click', () => applyLang(btn.dataset.lang));
  });

  /* ------------------------------------------------------------------------
     Hero Signature Live Sparkline Canvas
     ------------------------------------------------------------------------ */
  const sparkCanvas = document.getElementById('hero-sparkline');
  if (sparkCanvas) {
    const ctx = sparkCanvas.getContext('2d');
    const speedValEl = document.getElementById('hero-speed-val');
    let series = [12.8, 16.4, 15.9, 21.3, 24.5, 23.1, 28.4, 30.8, 29.2, 34.6, 36.2, 33.9, 37.4, 35.8];

    function drawSpark() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = sparkCanvas.clientWidth || 240;
      const h = sparkCanvas.clientHeight || 46;
      if (sparkCanvas.width !== Math.round(w * dpr) || sparkCanvas.height !== Math.round(h * dpr)) {
        sparkCanvas.width = Math.round(w * dpr);
        sparkCanvas.height = Math.round(h * dpr);
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);

      const maxV = Math.max(...series, 42) * 1.12;
      const topPad = 5;
      const botPad = 3;
      const usableH = h - topPad - botPad;
      const pts = series.map((v, i) => ({
        x: (i / (series.length - 1)) * (w - 4) + 2,
        y: topPad + usableH * (1 - v / maxV),
      }));

      const grad = ctx.createLinearGradient(0, topPad, 0, h - botPad);
      grad.addColorStop(0, 'rgba(86, 204, 242, 0.34)');
      grad.addColorStop(1, 'rgba(86, 204, 242, 0.0)');

      ctx.beginPath();
      ctx.moveTo(pts[0].x, pts[0].y);
      for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i].x, pts[i].y);
      ctx.lineTo(pts[pts.length - 1].x, h - botPad);
      ctx.lineTo(pts[0].x, h - botPad);
      ctx.closePath();
      ctx.fillStyle = grad;
      ctx.fill();

      ctx.beginPath();
      ctx.moveTo(pts[0].x, pts[0].y);
      for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i].x, pts[i].y);
      ctx.strokeStyle = 'rgba(86, 204, 242, 0.92)';
      ctx.lineWidth = 2;
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      ctx.stroke();
    }

    const ro = new ResizeObserver(drawSpark);
    ro.observe(sparkCanvas);
    drawSpark();

    if (!prefersReduced) {
      const wave = [36.4, 34.8, 38.1, 37.2, 33.6, 35.8];
      let idx = 0;
      setInterval(() => {
        const next = wave[idx % wave.length];
        idx++;
        series = series.slice(1).concat(next);
        if (speedValEl) speedValEl.textContent = next.toFixed(1);
        drawSpark();
      }, 1500);
    }
  }

  /* ------------------------------------------------------------------------
     Interactive Showcase Tabs (with smooth cross-fade settle)
     ------------------------------------------------------------------------ */
  const SHOWCASE_META = {
    main: { src: './assets/main-window.png', capKey: 'showcase.cap.main', dim: '1600×1000' },
    progress: { src: './assets/progress-dialog.png', capKey: 'showcase.cap.progress', dim: '32 streams' },
    settings: { src: './assets/settings-dialog.png', capKey: 'showcase.cap.settings', dim: 'EN / ID' },
    hard: { src: './assets/warning-hard.png', capKey: 'showcase.cap.hard', dim: '2-step guard' },
  };
  let activeShowcase = 'main';

  function replaySwap(el) {
    if (!el || prefersReduced) return;
    el.classList.remove('stage-swap');
    void el.offsetWidth;
    el.classList.add('stage-swap');
  }

  function updateShowcaseCaption(animate) {
    const img = document.getElementById('showcase-img');
    const cap = document.getElementById('showcase-cap-text');
    const tag = document.getElementById('showcase-cap-tag');
    if (!img || !cap) return;
    const item = SHOWCASE_META[activeShowcase] || SHOWCASE_META.main;
    img.src = item.src;
    if (animate) replaySwap(img);
    const dict = I18N[currentLang] || I18N.en;
    cap.textContent = dict[item.capKey] || '';
    if (tag) tag.textContent = item.dim;
  }

  document.querySelectorAll('[data-showcase-tab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      activeShowcase = btn.dataset.showcaseTab;
      document.querySelectorAll('[data-showcase-tab]').forEach((b) => {
        b.setAttribute('aria-selected', String(b === btn));
      });
      updateShowcaseCaption(true);
    });
  });

  /* ------------------------------------------------------------------------
     Interactive Two-Tier Security Explorer
     ------------------------------------------------------------------------ */
  let activeTier = 'hard';

  function updateSecurityView(animate) {
    const banner = document.getElementById('sec-tier-banner');
    const list = document.getElementById('sec-tier-list');
    const shot = document.getElementById('sec-tier-shot');
    const badge = document.getElementById('sec-tier-badge');
    if (!banner || !list || !shot) return;

    const dict = I18N[currentLang] || I18N.en;
    const isHard = activeTier === 'hard';
    banner.className = 'tier-banner ' + (isHard ? 'hard' : 'info');
    banner.querySelector('.banner-text').textContent = dict[isHard ? 'sec.hard.banner' : 'sec.info.banner'];
    list.innerHTML = [1, 2, 3]
      .map((n) => `<li>${dict[`sec.${activeTier}.p${n}`]}</li>`)
      .join('');
    shot.src = isHard ? './assets/warning-hard.png' : './assets/warning-info.png';
    if (animate) {
      replaySwap(banner);
      replaySwap(shot);
    }
    if (badge) {
      badge.className = 'pill ' + (isHard ? 'pill-warn' : 'pill-muted');
      badge.textContent = isHard ? 'Hard tier · 2-step confirmation' : 'Info tier · single-line notice';
    }
  }

  document.querySelectorAll('[data-sec-tab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      activeTier = btn.dataset.secTab;
      document.querySelectorAll('[data-sec-tab]').forEach((b) => {
        b.setAttribute('aria-selected', String(b === btn));
      });
      updateSecurityView(true);
    });
  });

  /* ------------------------------------------------------------------------
     Parallel Segments Pause / Play Toggle
     ------------------------------------------------------------------------ */
  const pauseBtn = document.getElementById('lanes-pause-btn');
  const lanesBox = document.getElementById('lanes-box');
  if (pauseBtn && lanesBox) {
    let paused = false;
    pauseBtn.addEventListener('click', () => {
      paused = !paused;
      lanesBox.classList.toggle('paused', paused);
      pauseBtn.textContent = paused ? 'Play' : 'Pause';
    });
  }

  /* ------------------------------------------------------------------------
     Copy-to-Clipboard Buttons
     ------------------------------------------------------------------------ */
  document.querySelectorAll('[data-copy-target]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = document.getElementById(btn.dataset.copyTarget);
      if (!target) return;
      const text = target.textContent.trim();
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).catch(() => {});
      }
      const prev = btn.textContent;
      btn.textContent = currentLang === 'id' ? 'Tersalin' : 'Copied';
      setTimeout(() => { btn.textContent = prev; }, 1300);
    });
  });

  /* ------------------------------------------------------------------------
     GitHub Releases Auto-Sync (dynamic version, filename, size, SHA command + 10m cache)
     ------------------------------------------------------------------------ */
  const releaseState = {
    tag: SITE_CONFIG.fallbackVersion,
    fileName: 'JustPressDownload-Setup-1.0.0.exe',
    sizeMB: '32',
    downloadUrl: SITE_CONFIG.githubRepo
      ? `https://github.com/${SITE_CONFIG.githubRepo}/releases/latest`
      : '#download',
  };

  function applyReleaseMetadata() {
    document.querySelectorAll('[data-release-ver]').forEach((el) => {
      el.textContent = releaseState.tag;
    });
    document.querySelectorAll('[data-github-download]').forEach((a) => {
      a.href = releaseState.downloadUrl;
      if (releaseState.downloadUrl.startsWith('http')) {
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
      }
    });
    const isId = currentLang === 'id';
    document.querySelectorAll('[data-release-btn]').forEach((el) => {
      el.textContent = isId
        ? `Unduh ${releaseState.fileName}`
        : `Download ${releaseState.fileName}`;
    });
    document.querySelectorAll('[data-release-hero-meta]').forEach((el) => {
      el.textContent = isId
        ? `Ukuran App < 100 MB (~${releaseState.sizeMB} MB Setup) · Tanpa Hak Admin`
        : `Under 100 MB App (~${releaseState.sizeMB} MB Setup) · No Admin Required`;
    });
    document.querySelectorAll('[data-release-step1]').forEach((el) => {
      el.textContent = isId
        ? `Unduh ${releaseState.fileName} (~${releaseState.sizeMB} MB, Windows 10 / 11 x64).`
        : `Download ${releaseState.fileName} (~${releaseState.sizeMB} MB, Windows 10 / 11 x64).`;
    });
    const shaEl = document.getElementById('sha-cmd');
    if (shaEl) {
      shaEl.textContent = `Get-FileHash .\\${releaseState.fileName} -Algorithm SHA256`;
    }
  }

  function hydrateReleaseData(data) {
    if (!data || typeof data !== 'object') return;
    if (data.tag_name) releaseState.tag = data.tag_name;
    const assets = Array.isArray(data.assets) ? data.assets : [];
    const asset =
      assets.find((x) => SITE_CONFIG.assetPattern.test(x.name)) ||
      assets.find((x) => /\.exe$/i.test(x.name));
    if (asset) {
      if (asset.name) releaseState.fileName = asset.name;
      if (typeof asset.size === 'number' && asset.size > 0) {
        releaseState.sizeMB = (asset.size / (1024 * 1024)).toFixed(1).replace(/\.0$/, '');
      }
      if (asset.browser_download_url) {
        releaseState.downloadUrl = asset.browser_download_url;
      }
    }
    applyReleaseMetadata();
  }

  async function syncGitHubRelease() {
    if (!SITE_CONFIG.githubRepo) return;
    const repoUrl = `https://github.com/${SITE_CONFIG.githubRepo}`;
    document.querySelectorAll('[data-github-repo]').forEach((a) => {
      a.href = repoUrl;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
    });
    applyReleaseMetadata();

    const cacheKey = `jpd-gh-release:${SITE_CONFIG.githubRepo}`;
    try {
      const cached = JSON.parse(sessionStorage.getItem(cacheKey) || 'null');
      if (cached && Date.now() - cached.ts < 10 * 60 * 1000 && cached.data) {
        hydrateReleaseData(cached.data);
        return;
      }
    } catch {}

    try {
      const res = await fetch(`https://api.github.com/repos/${SITE_CONFIG.githubRepo}/releases/latest`, {
        headers: { Accept: 'application/vnd.github+json' },
      });
      if (!res.ok) return;
      const data = await res.json();
      hydrateReleaseData(data);
      try {
        sessionStorage.setItem(cacheKey, JSON.stringify({ ts: Date.now(), data }));
      } catch {}
    } catch {}
  }

  applyLang(currentLang);
  initScrollReveals();
  initFloatingNav();
  syncGitHubRelease();
  revealPage();
})();
