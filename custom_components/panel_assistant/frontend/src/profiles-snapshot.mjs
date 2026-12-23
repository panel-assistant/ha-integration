// The profile library as Home Assistant last sent it, with the panels it covers, and what follows from the two:
// which panels use a profile, which revision is current, what a panel or a panel type is called.
export const sameRef = (a,b) => !!a && !!b && a.id === b.id && a.revision === b.revision;

export class ProfilesSnapshot {
  panels=[]; profiles=[]; assignments=[]; recovery=[]; discovery=null;
  generation=0; loaded=false; writable=false; storage=''; storedYamlBytes=null;
  #observations;

  // observations: what each panel reported of its own catalogue (PanelObservations).
  constructor(observations){this.#observations=observations;}

  // A snapshot carries two kinds of state with their own order. The library (profiles, assignments) advances by its
  // generation. Panels (the list, online, convergence) advance by the push the snapshot was sent after (`sent`):
  // a snapshot sent before a newer one already applied, or before a push that reported a panel unreachable, cannot
  // undo them. Home Assistant's pushes are the authority on reachability.
  // False when the library part was older and was left alone.
  apply(view,sent) {
    const panels=view.panels??[];
    if(this.#observations.listed(panels,sent))this.panels=panels;
    // Only a complete library snapshot advances the token used by central mutations.
    if(Number.isInteger(view.generation)&&view.generation<this.generation)return false;
    this.profiles=view.profiles??[];this.generation=view.generation;this.loaded=true;
    this.writable=view.writable!==false;this.storage=view.storage_status??'';
    this.storedYamlBytes=view.stored_yaml_bytes??null;
    this.assignments=view.assignments??[];this.recovery=view.recovery??[];
    this.discovery=view.discovery??null;
    return true;
  }

  // A save's reply names the generation it made, before the list that carries it.
  advance(generation) { if(generation>this.generation)this.generation=generation; }

  profile(key) { return this.profiles.find(p=>p.key===key); }
  panel(entryId) { return this.panels.find(p=>p.entry_id===entryId); }
  panelName(entryId) { return this.panel(entryId)?.title??entryId; }
  typeName(id) { return this.profiles.find(p=>p.source==='stock'&&p.ref.id===id&&p.is_head!==false)?.display_name??id; }

  #observed(active) {
    const matches=this.profiles.filter(p=>sameRef(p.ref,active?.ref));
    const source=active?.origin==='bundled'?'stock':active?.origin==='imported'?'custom':null;
    const preferred=matches.filter(p=>p.source===source);
    const candidates=preferred.length?preferred:matches;
    return candidates.find(p=>p.is_head!==false)??candidates[0];
  }
  // Two revisions are the same profile when they share a logical identity: custom revisions by profile_id, and a
  // supplied revision kept as history with its current one, so a panel running it still counts as using the profile.
  // Two current supplied revisions stay distinct.
  same(a,b) { return !!a&&!!b&&(a.key===b.key||!!a.profile_id&&a.profile_id===b.profile_id&&(a.source==='custom'&&b.source==='custom'||a.is_head===false||b.is_head===false)); }
  usage(profile) {
    return this.panels.flatMap(panel=>{
      const observation=this.#observations.of(panel.entry_id,{rows:true});
      if(!observation.fresh)return [];
      const active=observation?.catalog?.active;
      const member=this.#observed(active);
      return this.same(profile,member)?[{panel,observation,active,member}]:[];
    });
  }
  // Panels that use a profile by assignment: chosen for the panel, or what its default resolves to (a type default
  // with no panel of that hardware uses nothing).
  #assigned(profile) {
    return [...this.assignments.filter(a=>a.scope==='panel'&&this.same(profile,this.profile(a.key))),
      ...this.panels.filter(panel=>panel.default?.state==='assigned'&&!this.assignments.some(a=>a.scope==='panel'&&a.target===panel.entry_id)&&this.same(profile,this.profile(panel.default.key)))];
  }
  available() {
    const heads=this.profiles.filter(p=>p.is_head!==false);
    const score=profile=>{
      const usage=this.usage(profile);
      return [usage.filter(u=>u.observation.fresh).length,Number(profile.follower_count??0)+this.#assigned(profile).length,usage.length];
    };
    return heads.map(profile=>({profile,score:score(profile)})).filter(p=>p.score.some(Boolean))
      .sort((a,b)=>b.score[0]-a.score[0]||b.score[1]-a.score[1]||b.score[2]-a.score[2]||a.profile.display_name.localeCompare(b.profile.display_name))
      .map(p=>p.profile);
  }

  // Whether a revision a reply describes is the latest, by the newer of the reply and the applied list. A listed
  // revision goes by the list; one the list lacks was deleted if the list is at least as new as the reply, and is
  // simply too new for it otherwise.
  latest(profile,generation) {
    if(profile.is_head===false)return false;
    const listed=this.profile(profile.key);
    return listed?listed.is_head!==false:Number.isInteger(generation)&&generation>this.generation;
  }
}
