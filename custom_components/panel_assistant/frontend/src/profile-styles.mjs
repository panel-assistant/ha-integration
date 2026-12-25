// The pickers toolbar, the YAML editor, and its status, issue and difference rows. The Profiles and entity
// filter tabs use them; the editor's own theme is in profile-editor/index.mjs.
export const PROFILE_PARTS_CSS = `
  .profile-toolbar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:10px;margin:0 0 10px;background:var(--card);border:1px solid var(--card-border);border-radius:10px;box-shadow:0 6px 14px -12px var(--shadow)}
  .profile-pickers{display:flex;align-items:center;gap:8px;min-width:min(280px,100%);max-width:640px;flex:1 1 280px}
  .profile-pickers>label{flex:none;white-space:nowrap}
  .profile-toolbar select{min-width:0;max-width:100%;flex:0 1 auto;contain:paint}
  .profile-actions{display:flex;align-items:center;justify-content:flex-end;gap:12px;flex:0 1 auto;margin-left:auto;flex-wrap:wrap}
  .profile-toolbar.profile-toolbar-start .profile-actions{margin-left:0}
  .profile-action-group{display:flex;align-items:center;gap:7px;flex-wrap:wrap}
  .profile-action-group+.profile-action-group{padding-left:12px;border-left:1px solid var(--divider)}
  .profile-actions [hidden]{display:none}
  .profile-status{min-height:1.4em;margin:0 2px 10px;color:var(--text-soft)}
  .profile-status.error,.profile-status[data-kind=error]{color:var(--profile-danger-fg)}
  .profile-status.ok,.profile-status[data-kind=ok]{color:var(--fg-ok)}
  .profile-editor,.profile-source-fallback{height:min(60vh,640px);min-height:272px}
  .profile-editor{background:var(--input-bg2)}
  .profile-editor .cm-editor{height:100%;font-size:13px}
  .profile-editor .cm-scroller{overflow:auto;font-family:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace;line-height:1.45}
  .profile-editor .cm-gutters{background:var(--input-bg);color:var(--dim);border-right:1px solid var(--divider)}
  .profile-editor .cm-content{caret-color:var(--text)}
  .profile-editor .cm-activeLine,.profile-editor .cm-activeLineGutter{background:rgba(127,153,204,.09)}
  .profile-editor .cm-selectionBackground{background:rgba(77,121,195,.35)!important}
  .profile-editor .cm-tooltip{background:var(--card);color:var(--text);border-color:var(--border-strong)}
  .profile-source-fallback{display:block;box-sizing:border-box;width:100%;margin:0;padding:12px 16px;resize:vertical;border:0;border-radius:0;background:var(--input-bg2);color:var(--text);font:13px/1.45 ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace;tab-size:2}
  .profile-issues{display:flex;flex-direction:column;gap:7px}
  .profile-issue{border-left:3px solid var(--border-strong);padding:6px 8px;background:var(--input-bg2);border-radius:0 6px 6px 0;font-size:.84rem;overflow-wrap:anywhere}
  .profile-issue.error{border-left-color:#d05248}
  .profile-issue.warning{border-left-color:var(--fg-warn)}
  .profile-issue.info{border-left-color:#4284bb}
  .profile-issue-loc{display:block;color:var(--dim);font-size:.74rem;margin-bottom:2px}
  .profile-empty{font-size:.84rem;color:var(--dim)}
  .profile-diff{display:flex;flex-direction:column;gap:7px}
  .profile-diff-row{display:grid;grid-template-columns:minmax(90px,.8fr) minmax(0,1.2fr);gap:8px;padding:6px 0;border-bottom:1px solid var(--divider);font-size:.82rem}
  .profile-diff-row:last-child{border-bottom:0}
  .profile-diff-path{color:var(--accent);font-family:ui-monospace,SFMono-Regular,Consolas,monospace;min-width:0;overflow-wrap:anywhere}
  .profile-diff-value{min-width:0;overflow-wrap:anywhere}
  @media (max-width:857px){.profile-toolbar{padding:8px}.profile-actions .pbtn{text-align:center;padding-left:5px;padding-right:5px}.profile-editor,.profile-source-fallback{height:52vh;min-height:226px}}
  @media (max-width:520px){.profile-pickers{min-width:100%;max-width:none}.profile-actions{width:100%;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:7px;margin-left:0}.profile-action-group{display:contents}.profile-action-group+.profile-action-group{padding-left:0;border-left:0}.profile-toolbar select{font-size:.82rem}}
  .profile-toolbar.profile-toolbar-start{align-items:center}
  .profile-toolbar-start select,.profile-toolbar-start .pbtn{box-sizing:border-box;height:32px}
  .profile-toolbar-start select{padding:0 8px;border-radius:6px;border:1px solid var(--border2);background:var(--input-bg2);color:var(--text);font:inherit;font-weight:600}
  .profile-toolbar-start .profile-pickers{flex:1 1 22rem;min-width:min(14rem,100%)}
  .profile-toolbar-status{flex:1 1 14rem;min-width:0;color:var(--dim);font-size:.82rem;overflow-wrap:anywhere}
  .profile-toolbar-status [data-kind=error]{color:var(--profile-danger-fg)}
  @media (max-width:600px){.profile-toolbar-status{flex-basis:100%}}
  @media (max-width:520px){.profile-toolbar-compact .profile-pickers{flex:1 1 0;min-width:0}.profile-toolbar-compact .profile-actions{width:auto;display:flex}}
`;
