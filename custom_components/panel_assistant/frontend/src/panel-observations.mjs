// What each panel last reported of its profile catalogue, and whether that still counts. Several reads of one
// panel can be in flight at once (a fleet sweep, two pushed changes, the chosen panel's desired state, an
// explicit read), so every answer goes through land(), and nothing stores whether an observation is current:
// of() works that out when the tab is drawn, from the panel being online now, in the same online
// period the read began in, with no newer read having failed.
export class PanelObservations {
  // Each panel's catalogue revision as Home Assistant last pushed it, and the key it was last read at: a panel
  // is read again only when its key has moved since.
  #revision=new Map(); #readAt=new Map();
  #observed=new Map(); #failedAt=new Map(); #readOrder=new Map(); #landed=new Map(); #online=new Map(); #epoch=new Map();
  // Each push is numbered; #downSeq holds the push that last reported a panel unreachable, and #appliedSent the
  // push the newest applied list was sent after.
  #pushSeq=0; #downSeq=new Map(); #appliedSent=0;

  // The number of the newest push, stamped on every list read when it is sent.
  get sent(){return this.#pushSeq;}

  // The panel list Home Assistant pushed, and the page's own panels. A panel it reports unreachable is offline at
  // once; coming back online waits for listed(), which starts its new online period.
  pushed(rows,panels){
    this.#revision=new Map(rows.map(row=>[row.entry_id,row.catalog]));
    this.#pushSeq++;
    for(const row of rows)if(row.state!=='reachable'){
      this.#downSeq.set(row.entry_id,this.#pushSeq);this.#online.set(row.entry_id,false);
      const panel=panels.find(p=>p.entry_id===row.entry_id);if(panel)panel.online=false;
    }
  }

  // The panels of a list read sent after push `sent`. Returns false, changing nothing, for one sent before a list
  // already applied. A list sent before a push that reported a panel unreachable cannot bring it back.
  listed(panels,sent){
    if(sent<this.#appliedSent)return false;
    this.#appliedSent=sent;
    // A panel coming online starts a new online period: what it reported before is no longer current.
    for(const panel of panels){
      const online=panel.online===true&&!((this.#downSeq.get(panel.entry_id)??0)>sent);
      panel.online=online;
      if(online&&this.#online.get(panel.entry_id)!==true)this.#epoch.set(panel.entry_id,(this.#epoch.get(panel.entry_id)??0)+1);
      this.#online.set(panel.entry_id,online);
    }
    return true;
  }

  // The panel's online period and the catalogue marker Home Assistant last pushed.
  key(entry){return `${this.#epoch.get(entry)??0}:${this.#revision.get(entry)}`;}

  // The one key every read about a panel is stamped with when it is sent and checked against when it lands, and
  // every result shown is held against: the panel, its online period, the catalogue marker Home Assistant last
  // pushed, and whether it is online now. Any change makes what was read before history.
  session(entry){return `${entry}|${this.key(entry)}|${this.#online.get(entry)===true?'on':'off'}`;}

  begin(entry){
    const order=(this.#readOrder.get(entry)??0)+1;this.#readOrder.set(entry,order);
    return {entry,order,epoch:this.#epoch.get(entry)??0,key:this.key(entry)};
  }

  // An answer lands only when its read began after the one shown; a failed read (no catalogue) keeps what was
  // observed but stops it counting as current.
  land(read,catalog){
    if(read.order<=(this.#landed.get(read.entry)??0))return;
    this.#landed.set(read.entry,read.order);
    // Answered for this online period at this revision: read again only when either moves, so a panel back
    // online is read again. A failed read is tried once more on a later push (a busy panel recovers without
    // reconnecting); a second failure at the same key waits for a move or Refresh, never every push.
    if(catalog){this.#observed.set(read.entry,{catalog,epoch:read.epoch,key:read.key,failed:false});this.#failedAt.delete(read.entry);this.#readAt.set(read.entry,read.key);}
    else{
      this.#observed.set(read.entry,{...this.#observed.get(read.entry),failed:true});
      if(this.#failedAt.get(read.entry)===read.key)this.#readAt.set(read.entry,read.key);else this.#failedAt.set(read.entry,read.key);
    }
  }

  // `fresh`: read in this online period at the catalogue marker Home Assistant last pushed. A replaced session
  // moves the marker without the panel going offline, so it makes every earlier read history at once; recovery,
  // a Check result and Panel tools' list for the Check panel go by it. `held`: read in this online period. The
  // fleet rows go by it, so the overview stays still while a later read is in flight (23d67b14) and changes
  // when that read lands. `failed`: the last read at the current key failed.
  of(entry,{rows=false}={}){
    const observed=this.#observed.get(entry);
    const held=!!observed?.catalog&&!observed.failed&&this.#online.get(entry)===true&&observed.epoch===(this.#epoch.get(entry)??0);
    return {catalog:observed?.catalog,fresh:rows?held:held&&observed.key===this.key(entry),failed:this.#failedAt.get(entry)===this.key(entry)};
  }

  // The online panels whose catalogue may have moved since they were last read.
  moved(panels){return new Set(panels.filter(p=>p.online&&this.#readAt.get(p.entry_id)!==this.key(p.entry_id)).map(p=>p.entry_id));}
}
