/**
 * Analytics — provider-agnostic `trackEvent()` over GoatCounter.
 *
 * ── WHY GOATCOUNTER ──────────────────────────────────────────────────────
 * It stores nothing on the visitor's device: no cookies, no localStorage, no
 * fingerprint. Under UK PECR that means no consent banner, which matters here
 * because the headline metric is *what share of arrivals collect a plaque* —
 * a consent dialog in front of the map would depress the very number this is
 * measuring, and would only ever report on the subset who accepted.
 *
 * ── CONFIGURATION POINT ──────────────────────────────────────────────────
 * ENDPOINT is the only line tying this project to a provider. Set it to '' to
 * switch analytics off entirely; swap `send()` to move to another provider.
 * No other module knows which service is in use.
 * ─────────────────────────────────────────────────────────────────────────
 *
 * GoatCounter has no structured event properties — an event is a path. So the
 * dimensions that matter are folded into the path (`collect/verified`,
 * `category/music`), and everything else is deliberately dropped rather than
 * fragmenting the dashboard. See docs/analytics-plan.md for the taxonomy and
 * how each success metric is derived.
 *
 * Nothing sent from here can locate anyone: no coordinates, no addresses, no
 * plaque ids, no identifiers of any kind (PRD §62, §64).
 */

// A packaged build can switch analytics off with `window.LU_ENV.analytics = false`
// (the iOS bundle does, until it has a privacy policy: decision D-4).
const ENDPOINT = globalThis.LU_ENV?.analytics === false ? '' : 'https://nyatasha.goatcounter.com/count';
const SCRIPT_SRC = 'https://gc.zgo.at/count.js';

/** Event name → GoatCounter path + human-readable title. */
function describe(name, props = {}) {
  switch (name) {
    // Return signal: derived from the game progress already in localStorage,
    // so it needs no identifier and no additional storage.
    case 'page_view':
      return props.returning
        ? ['visit/returning', 'Visit · returning with progress']
        : ['visit/new', 'Visit · new'];

    // Activation and strong activation. Announced by the app as thresholds are
    // crossed, so the provider never has to aggregate per visitor.
    case 'milestone':
      return [`milestone/${props.count}`, `Milestone · ${props.count} discoveries`];

    case 'discovery_collected':
      return props.verified
        ? ['collect/verified', 'Discovery collected · verified on location']
        : ['collect/seen', 'Discovery collected · marked as seen'];

    case 'iconic_collected':   return ['collect/iconic', 'Iconic discovery collected'];

    case 'find_next_clicked':
      return props.another
        ? ['find-next/another', 'Find next · choose another']
        : ['find-next', 'Find my next discovery'];

    case 'location_invite_shown':    return ['location/invited',  'Location invitation shown'];
    case 'location_invite_accepted': return ['location/accepted',  'Location invitation accepted'];
    case 'location_invite_declined': return ['location/declined',  'Location invitation declined'];
    case 'location_requested': return ['location/requested', 'Location requested'];
    case 'location_granted':   return ['location/granted',   'Location granted'];
    case 'location_denied':    return ['location/denied',    'Location denied'];
    case 'near_me_used':       return ['near-me',            'Near me opened'];

    case 'category_selected':  return [`category/${props.category}`, `Category · ${props.category}`];
    case 'theme_selected':     return [`theme/${props.theme}`, `Theme · ${props.theme}`];
    case 'search_used':        return [`search/${props.kind}`, `Search · ${props.kind}`];
    case 'filter_applied':     return [`filter/${props.group}`, `Filter · ${props.group}`];

    case 'plaque_opened':      return ['plaque-open',  'Discovery opened'];
    case 'collect_clicked':    return ['collect-tap',  'Collect tapped'];
    case 'directions_clicked': return ['directions',   'Directions opened'];
    case 'wikipedia_clicked':  return ['wikipedia',    'Wikipedia opened'];

    case 'achievement_unlocked': return [`achievement/${props.achievement}`, `Achievement · ${props.achievement}`];
    case 'my_london_opened':   return ['my-london', 'My London opened'];
    case 'share_clicked':      return ['share',     'Share tapped'];
    case 'share_mode':         return [`share/${props.mode}`, `Shared as ${props.mode}`];

    // Quests are all live from the first load — there is no "start" to record.
    // Tapping a quest card is the intent signal, so the id is kept.
    case 'quest_opened':       return [`quest/open/${props.quest}`, `Quest opened · ${props.quest}`];
    case 'quest_completed':    return [`quest/done/${props.quest}`, `Quest complete · ${props.quest}`];

    // Walks. The slug is the dimension worth keeping — there are four of them,
    // they are editorial choices, and knowing which one people follow is the
    // whole question. Opened → started → completed is the walk funnel.
    case 'walks_opened':       return ['walk/index',                   'Walks tab opened'];
    case 'walk_opened':        return [`walk/open/${props.walk}`,      `Walk opened · ${props.walk}`];
    case 'walk_started':       return [`walk/start/${props.walk}`,     `Walk started · ${props.walk}`];
    case 'walk_completed':     return [`walk/done/${props.walk}`,      `Walk complete · ${props.walk}`];
    case 'walk_directions':    return [`walk/route/${props.walk}`,     `Walk route opened · ${props.walk}`];
    case 'walk_shared':        return [`walk/share/${props.walk}`,     `Walk shared · ${props.walk}`];

    // First deliberate touch of the map — pan, zoom or a marker tap. Fired at
    // most once per page load, so it reads as "share of arrivals who engaged
    // with the map at all" rather than as a volume of gestures.
    case 'map_interacted':     return ['map-interact', 'Map interacted with'];

    // The generated static pages (plaques, categories, walks) — where search
    // traffic lands. `kind` is the page type, never the subject: which page was
    // read is already the GoatCounter pageview path.
    case 'static_page_view':   return [`page/${props.kind}`,       `Static page · ${props.kind}`];
    case 'static_to_app':      return [`open-app/${props.kind}`,   `Opened the map from a ${props.kind} page`];
    case 'static_share':       return [`share/page/${props.kind}`, `Shared a ${props.kind} page`];

    // The A–Z directory at blue-plaques/. Opening it is `page/directory` above.
    // What was typed is never sent — only that the search box was used, once
    // per page load. The category is the app's own slug, one of nine.
    case 'directory_search':   return ['directory/search',       'Directory search used'];
    case 'directory_category': return [`directory/category/${props.category}`,
                                       `Directory filtered · ${props.category}`];
    case 'directory_letter':   return ['directory/a-z',          'Directory A–Z letter chosen'];
    case 'directory_plaque':   return ['directory/open-plaque',  'Plaque page opened from the directory'];
    case 'directory_map':      return ['directory/show-on-map',  'Show on map from the directory'];

    case 'install_prompt_shown': return [props.manual ? 'install/opened' : 'install/offered',
                                        props.manual ? 'Home Screen opened from My London' : 'Home Screen offered'];
    case 'install_outcome':      return [`install/${props.outcome}`, `Home Screen ${props.outcome}`];
    case 'install_dismissed':    return ['install/dismissed', 'Home Screen dismissed'];

    case 'backup_created':     return ['backup/created',  'Backup link created'];
    case 'backup_restored':    return ['backup/restored', 'Backup restored'];

    default:                   return [name.replace(/_/g, '-'), name];
  }
}

/* ── Transport ──────────────────────────────────────────────────────────── */

const buffer = [];
const MAX_BUFFER = 300;
const queue = [];
let ready = false;

function flush() {
  while (queue.length) {
    const [path, title] = queue.shift();
    try {
      window.goatcounter.count({ path, title, event: true });
    } catch { /* a blocked or failed beacon must never break the app */ }
  }
}

function send(path, title) {
  if (!ENDPOINT) return;
  queue.push([path, title]);
  if (ready && window.goatcounter?.count) flush();
}

function loadScript(allowLocal) {
  window.goatcounter = { ...(window.goatcounter || {}), allow_local: allowLocal };
  const script = document.createElement('script');
  script.async = true;
  script.src = SCRIPT_SRC;
  script.dataset.goatcounter = ENDPOINT;
  script.addEventListener('load', () => { ready = true; flush(); });
  script.addEventListener('error', () => {
    console.info('[Once Lived Here: London] Analytics blocked or unavailable — the app is unaffected.');
  });
  document.head.appendChild(script);
}

/**
 * @param {{returning: boolean}} visit  computed from saved progress, so the
 * return-visit metric works without any tracking identifier.
 */
export function initAnalytics(visit = {}) {
  loadProvider();
  trackEvent('page_view', visit);
}

/**
 * Start the provider without claiming an app page view.
 *
 * The generated static pages use this: they want the automatic pageview (which
 * is what tells us a plaque page was read at all) and their own page-type
 * event, but `visit/new` vs `visit/returning` is a statement about the app's
 * saved progress, which a static page has no business reading.
 *
 * Idempotent — the second call is a no-op.
 */
let loaded = false;
export function loadProvider() {
  if (loaded || !ENDPOINT) return;
  loaded = true;
  // GoatCounter ignores localhost by default. `?gc=local` opts in so the
  // integration can be verified before deploying.
  loadScript(new URLSearchParams(location.search).get('gc') === 'local');
}

/**
 * Record a product event.
 *
 * Callers pass categorical properties only — fame tier, category slug,
 * verified true/false, counts. Never coordinates, never free text.
 */
export function trackEvent(name, properties = {}) {
  const [path, title] = describe(name, properties);
  buffer.push({ name, properties, path, at: Date.now() });
  if (buffer.length > MAX_BUFFER) buffer.shift();
  send(path, title);
}

/** Development helper — surfaced on window.__lu in app.js. */
export function recordedEvents() { return buffer.slice(); }
