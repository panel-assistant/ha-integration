// The Profiles page's two row lists: every panel with its stored choice and reported state, and the profiles the
// chosen panel holds. Facts are worked out from the library and what the panels reported; the page owns the menus'
// contents, what is enabled and every action.
import { formatFrontendMessage } from './frontend-localization.mjs';
import { sameRef } from './profiles-snapshot.mjs';

const ATTENTION = new Set(['ambiguous','refused','rejected','rolled_back','unsupported','error']);
// A profile the panel rejected or rolled back would fail the same way again; the owner chooses another.
const SEND_AGAIN = new Set(['refused','error']);
// What "Profiles on this panel" lists: what the panel runs, is switching to, or matches its hardware. The panel
// keeps every supplied profile so it can choose by itself; only the list is shorter. Several revisions of one
// profile show once: the running one, else the newest (approved draft 9); a row being switched to keeps its chip.
export function installedRows(catalog) {
  const shown = (catalog?.profiles ?? []).filter(p => p.active === true || p.selected === true || p.matches_this_device === true);
  const rank = p => (p.active === true ? 1 : 0);
  // A custom copy can keep its supplied profile's id, so a profile is its id and where it came from.
  const byId = new Map();
  for (const row of shown) {
    const id = `${row.origin}:${row.ref?.id}`;
    const kept = byId.get(id);
    if (!kept || rank(row) > rank(kept) || (rank(row) === rank(kept) && String(row.imported_at ?? '') > String(kept.imported_at ?? ''))) byId.set(id, row);
  }
  return [...byId.values()].sort((a, b) => rank(b) - rank(a) || String(a.display_name ?? '').localeCompare(String(b.display_name ?? '')));
}
const MATCH_FIELDS = new Map([
  ['product_version','matchProductName'], ['model','matchModel'], ['device','matchDevice'],
]);
const MATCH_OPERATORS = new Map([
  ['equals','matchEquals'], ['starts_with','matchStartsWith'], ['contains','matchContains'],
]);
function matchedRuleLine(rule, messages) {
  const predicates = rule?.predicates;
  if (!Array.isArray(predicates) || !predicates.length) return '';
  const parts = [];
  for (const predicate of predicates) {
    const field = MATCH_FIELDS.get(predicate?.field);
    const operator = MATCH_OPERATORS.get(predicate?.op);
    if (!field || !operator || typeof predicate.actual !== 'string' || typeof predicate.value !== 'string' ||
        !predicate.actual.trim() || !predicate.value.trim()) return '';
    parts.push(formatFrontendMessage(messages.matchPredicate, {
      field:messages[field],actual:predicate.actual,operator:messages[operator],value:predicate.value,
    }));
  }
  return formatFrontendMessage(messages.matchedOn,{predicates:parts.join(' · ')});
}
export const matchRefKey = ref => JSON.stringify([ref.id,ref.revision]);

export function stateName(state, messages) {
  return messages[({assigned:'stateAssigned',unassigned:'stateUnassigned',ambiguous:'stateAmbiguous',pending:'statePending',delivered:'stateDelivered',refused:'stateRefused',offline:'stateOffline',applying:'stateApplying',applied:'stateApplied',current:'stateCurrent',rejected:'stateRejected',rolled_back:'stateRolledBack',unsupported:'stateUnsupported',error:'stateError',unknown:'stateUnknown'})[state]]??state??'—';
}
// A panel's delivery state. `observed` is the newer reading of it made for the Check panel, if this is that panel.
function panelStatus(panel, observed, observation) {
  const status=(observed&&(!panel.convergence||sameRef(observed.desired_ref,panel.convergence.desired_ref))?observed:panel.convergence)??{};
  const enrolled=!!status.desired_ref&&!['unassigned','ambiguous'].includes(status.state);
  // A stale or incomplete receipt cannot mark a newer desired revision applied.
  let state=status.state==='applied'&&!sameRef(status.desired_ref,status.applied_ref)?'pending':status.state;
  // Native current is a fresh observation, not a durable managed-application receipt.
  // A fresh different profile also supersedes an older applied receipt.
  if(['current','applied'].includes(state)&&observation?.fresh){
    const active=observation.catalog?.active,phase=observation.catalog?.activation?.state;
    if(!active)state='unknown';
    else if(!sameRef(status.desired_ref,active.ref))state='pending';
    else if(phase!=='active')state=['pending','applying','rejected','rolled_back'].includes(phase)?phase:'unknown';
  }
  if(['current','applied'].includes(state)&&(!panel.online||!observation?.fresh))state=panel.online?'unknown':'offline';
  if(status.error&&['current','applied'].includes(state))state='error';
  const healthy=enrolled&&['current','applied'].includes(state)&&observation?.fresh
    &&observation.catalog?.activation?.state==='active'&&sameRef(status.desired_ref,observation.catalog?.active?.ref)&&!status.error;
  return {status,state:state??'unknown',enrolled,healthy:!!healthy};
}
// The panel's hardware, as the panel's own catalogue names the supplied profile matching it.
const hardwareName = catalog => catalog?.profiles?.find(p=>p.origin==='bundled'&&p.matches_this_device===true)?.display_name??'';
// One panel's row: its stored assignment in the menu, and its state only from what the panel reports
// (panelStatus). The two are never merged: a saved choice is not proof of what runs.
export function panelRowFacts(panel, {library, observations, observed, messages:m}) {
  const observation=observations.of(panel.entry_id,{rows:true});
  const {status,state,enrolled,healthy}=panelStatus(panel,observed,observation);
  const catalog=observation?.catalog;
  const stored=library.assignments.find(a=>a.scope==='panel'&&a.target===panel.entry_id);
  // What "no choice for this panel" gives, as Home Assistant's resolver reports it for this panel with any
  // panel override set aside (panel.default): a shared type default with its own type, or the supplied
  // automatic profile. Nothing is guessed here; with no resolution the option is plain Automatic.
  const resolved=panel.default?.state==='assigned'?panel.default:null;
  const fallback=resolved?library.profile(resolved.key):null;
  const automatic=fallback&&resolved.scope==='type'?formatFrontendMessage(m.everyType,{profile:fallback.display_name,type:library.typeName(resolved.target)}):fallback?formatFrontendMessage(m.automaticNamed,{profile:fallback.display_name}):m.automatic;
  // Supplied profiles count only in the exact version this panel's app holds and can run: another version of the
  // same profile can use rules the app does not know, and is refused. An imported profile can share the id.
  // After an app update it can also keep an older version, which it refuses where the newer one fixes its relays to
  // another board. Its list does not say so, so a version beside one that does not match is left out.
  const bundled=(catalog?.profiles??[]).filter(p=>p.origin==='bundled');
  const held=bundled.filter(p=>p.compatible===true&&!bundled.some(q=>q.ref.id===p.ref.id&&!sameRef(q.ref,p.ref)&&q.matches_this_device!==true));
  const matching=new Set(held.filter(p=>p.matches_this_device===true).map(p=>matchRefKey(p.ref)));
  const heads=library.profiles.filter(p=>p.is_head!==false);
  // For a panel matched to the wrong hardware: the app takes a supplied profile on any hardware unless it fixes the relays.
  const usable=new Set(held.map(p=>matchRefKey(p.ref))),elsewhere=new Set(bundled.filter(p=>p.matches_this_device!==true).map(p=>matchRefKey(p.ref)));
  const others=heads.filter(p=>p.source==='stock'&&elsewhere.has(matchRefKey(p.ref))&&(p.key===stored?.key||!p.own_board_only&&usable.has(matchRefKey(p.ref))))
    .sort((a,b)=>a.display_name.localeCompare(b.display_name));
  // One already saved stays under its label, so reopening the page does not make it look like a match.
  const choices=heads.filter(p=>!others.includes(p)&&(p.source==='custom'||matching.has(matchRefKey(p.ref))||p.key===stored?.key));
  const offline=!panel.online;
  const tone=offline?'wait':healthy?'ok':ATTENTION.has(state)?'bad':enrolled?'wait':'';
  const chip=offline?m.offlineShort:healthy?m.stateUpToDate:ATTENTION.has(state)?stateName(state,m):!enrolled&&observation?.fresh&&catalog?.active?m.stateRunning:stateName(state,m);
  // What the panel reports it runs, apart from the saved choice; only when the row is not simply up to date.
  const reported=catalog?.active;
  const runs=!healthy&&reported?formatFrontendMessage(observation?.fresh&&!offline?m.runsProfile:m.lastRanProfile,{profile:`${reported.display_name??reported.ref.id} · ${String(reported.ref.revision).slice(0,8)}`}):'';
  // The panel's own reason for a failed update when it is a sentence; a bare code tells the owner nothing.
  const reason=!healthy&&/\s/.test(status.error??'')?status.error:'';
  // A profile the panel rejected or rolled back is not sent again when it reconnects.
  const note=[!offline?'':['rejected','rolled_back'].includes(state)?stateName(state,m):m.updatesOnReconnect,reason,runs].filter(Boolean).join(' · ');
  return {entry:panel.entry_id,title:panel.title,hardware:hardwareName(catalog),automatic,value:stored?.key??'',
    choices:choices.map(p=>[p.key,`${p.display_name}${p.source==='stock'?` · ${m.stock}`:''}`]),others:others.map(p=>[p.key,p.display_name]),tone,chip,note,again:SEND_AGAIN.has(state)&&!offline&&(SEND_AGAIN.has(status.state)||observations.of(panel.entry_id).fresh)};
}
export function panelRow(row, m) {
  // frow lends the row the shared field-row menu style; .pr-prow sets its grid.
  const el=document.createElement('div');el.className='frow pr-prow';
  const name=document.createElement('span');name.className='pr-pname';name.textContent=row.title;
  if(row.hardware){const hw=document.createElement('small');hw.textContent=row.hardware;name.append(hw);}
  const choice=document.createElement('span');choice.className='pr-pchoice';
  const menu=document.createElement('select');menu.dataset.entry=row.entry;menu.setAttribute('aria-label',formatFrontendMessage(m.profileFor,{panel:row.title}));
  choice.append(menu);
  const state=document.createElement('span');state.className='pr-pstate';
  if(row.again){const again=document.createElement('button');again.type='button';again.className='pbtn';again.dataset.entry=row.entry;again.textContent=m.sendAgain;state.append(again);el.again=again;}
  const words=document.createElement('span');
  const chip=document.createElement('span');chip.className=`pr-chip${row.tone?` ${row.tone}`:''}`;chip.textContent=row.chip;words.append(chip);
  if(row.note){const note=document.createElement('small');note.textContent=row.note;words.append(note);}
  state.append(words);
  el.append(name,choice,state);el.menu=menu;
  return el;
}

// Each listed profile's row, as the panel last reported it. `rules` holds the match rules read in this session, or null.
export function installedFacts(catalog, {library, fresh, rules, messages:m}) {
  const pinned=catalog?.selection?.mode==='pinned';
  return installedRows(catalog).map(row=>{
    // Any kept revision counts as in the library; only a current one can be assigned.
    const kept=library.profiles.some(p=>sameRef(p.ref,row.ref));
    const inLibrary=library.profiles.find(p=>p.is_head!==false&&p.source===(row.origin==='bundled'?'stock':'custom')&&sameRef(p.ref,row.ref));
    return {ref:row.ref,name:row.display_name??row.ref.id,running:row.active===true,switching:row.selected===true&&row.active!==true,fresh,
      origin:row.origin==='bundled'?m.stock:m.custom,bundled:row.origin==='bundled',
      matchedRule:matchedRuleLine(row.origin==='bundled'?rules?.get(matchRefKey(row.ref)):null,m),
      why:row.active===true?(pinned?m.rowPinned:m.rowAuto):row.selected===true?m.rowSelected:m.rowMatches,
      capture:row.origin!=='bundled'&&!kept,use:row.active!==true&&row.selected!==true&&!!inLibrary};
  });
}
export function installedRow(item, m) {
  if(item.empty){const p=document.createElement('p');p.className='profile-empty';p.textContent=item.empty;return p;}
  const el=document.createElement('div');el.className='pr-irow';
  const name=document.createElement('span');name.className='pr-iname';name.textContent=item.name;
  if(item.running||item.switching){const chip=document.createElement('span');chip.className='pr-chip run';chip.textContent=item.fresh?(item.running?m.chipRunning:m.chipSwitching):(item.running?m.chipLastRunning:m.chipLastSwitching);name.append(' ',chip);}
  const why=document.createElement('small');why.textContent=`${item.origin} · ${item.why}`;
  el.append(name,why);
  if(item.matchedRule){
    const matched=document.createElement('small');matched.textContent=item.matchedRule;el.append(matched);
  }
  if(item.capture||item.use){
    const button=document.createElement('button');button.type='button';button.className='pbtn';
    button.dataset.ref=JSON.stringify(item.ref);button.dataset.origin=item.bundled?'bundled':'imported';button.dataset.action=item.capture?'capture':'use';
    button.textContent=item.capture?m.copyToLibrary:m.useThis;el.append(button);el.button=button;
  }
  return el;
}
