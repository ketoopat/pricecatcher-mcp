// Islands: Base UI components laid over the plain HTML. The page is complete without them (AI tools
// and visitors without JavaScript read the built HTML), and site.js still owns the data: it picks
// and sorts published numbers. These pieces only replace the controls:
//   - every native <select> marked data-ui="select"  -> Base UI Select
//   - every chip group (.chips)                       -> Base UI ToggleGroup
//   - the home page's area form                       -> Base UI Dialog (window.HT.openArea)
//   - window.confirm for "Remove all"                 -> Base UI AlertDialog (window.HT.confirm)
// The native controls stay in the page, hidden, and stay the source of truth: an island changes
// them and fires the same events a visitor would, so site.js needs no second code path. If this
// file fails to load, the native controls simply stay visible and work as before.
import * as React from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { Select } from "@base-ui/react/select";
import { ToggleGroup } from "@base-ui/react/toggle-group";
import { Toggle } from "@base-ui/react/toggle";
import { Dialog } from "@base-ui/react/dialog";
import { AlertDialog } from "@base-ui/react/alert-dialog";
import { CSPProvider } from "@base-ui/react/csp-provider";

type Strings = Record<string, string>;
const T: Strings = JSON.parse(document.getElementById("i18n")?.textContent || "{}");

// The site's Content Security Policy allows no inline <style> tags, so Base UI must not write any;
// the one rule it would add (hide the Select popup's scrollbar) is not needed.
function mount(host: Element, node: React.ReactNode) {
  createRoot(host).render(<CSPProvider disableStyleElements>{node}</CSPProvider>);
}

// One inline icon, no box around it (it marks the control as a menu; the words carry the meaning).
function Chevron() {
  return (
    <svg className="ui-chevron" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
function Check() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

// ---------- Select: mirrors a native <select> ----------
// Base UI keeps an empty value apart from "nothing chosen", so "" (Malaysia / whole state) gets a
// stand-in while it is inside the island.
const EMPTY = "\u0000all";
const toUi = (v: string) => (v === "" ? EMPTY : v);
const fromUi = (v: string) => (v === EMPTY ? "" : v);

type Option = { value: string; label: string };
function readSelect(sel: HTMLSelectElement) {
  return {
    options: Array.from(sel.options).map((o): Option => ({ value: toUi(o.value), label: o.textContent || "" })),
    value: toUi(sel.value),
    disabled: sel.disabled,
  };
}

// Follows the native select: its options (site.js fills them), its value and whether it is disabled.
// site.js fires "ht:sync" after it sets a value itself.
function useNativeSelect(sel: HTMLSelectElement) {
  const [state, setState] = React.useState(() => readSelect(sel));
  React.useEffect(() => {
    const update = () => setState(readSelect(sel));
    const watch = new MutationObserver(update);
    watch.observe(sel, { childList: true, attributes: true, attributeFilter: ["disabled"] });
    sel.addEventListener("ht:sync", update);
    sel.addEventListener("change", update);
    update();
    return () => { watch.disconnect(); sel.removeEventListener("ht:sync", update); sel.removeEventListener("change", update); };
  }, [sel]);
  const choose = (v: string) => {
    sel.value = fromUi(v);
    sel.dispatchEvent(new Event("change", { bubbles: true }));
  };
  return { ...state, choose };
}

function UiSelect({ sel, label }: { sel: HTMLSelectElement; label: string }) {
  const { options, value, disabled, choose } = useNativeSelect(sel);
  const items = options.map((o) => ({ value: o.value, label: o.label }));
  return (
    <Select.Root items={items} value={value} disabled={disabled} modal={false}
      onValueChange={(v) => { if (typeof v === "string") choose(v); }}>
      <Select.Trigger className="ui-select" aria-label={label}>
        <Select.Value className="ui-select-value" />
        <Select.Icon className="ui-select-icon"><Chevron /></Select.Icon>
      </Select.Trigger>
      <Select.Portal>
        <Select.Positioner className="ui-positioner" sideOffset={8} alignItemWithTrigger={false}>
          <Select.Popup className="ui-popup">
            <Select.List className="ui-list">
              {options.map((o) => (
                <Select.Item key={o.value} value={o.value} className="ui-item">
                  <Select.ItemText>{o.label}</Select.ItemText>
                  <Select.ItemIndicator className="ui-item-check"><Check /></Select.ItemIndicator>
                </Select.Item>
              ))}
            </Select.List>
          </Select.Popup>
        </Select.Positioner>
      </Select.Portal>
    </Select.Root>
  );
}

// The words of the <label> around a select, without the select's own options.
function labelText(sel: HTMLSelectElement): string {
  const lab = sel.closest("label");
  if (!lab) return sel.getAttribute("aria-label") || "";
  const copy = lab.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("select, .ui-host").forEach((x) => x.remove());
  return (copy.textContent || "").trim();
}

function upgradeSelect(sel: HTMLSelectElement) {
  if (sel.dataset.uiDone) return;
  sel.dataset.uiDone = "1";
  const host = document.createElement("span");
  host.className = "ui-host";
  sel.after(host);
  sel.hidden = true;
  sel.tabIndex = -1;
  mount(host, <UiSelect sel={sel} label={labelText(sel)} />);
}

// ---------- ToggleGroup: mirrors a row of native chip buttons ----------
// The native buttons keep their site.js click handlers; pressing a chip here clicks its native twin.
// site.js marks the chosen one with the class "on", which the island follows.
function readChips(group: HTMLElement) {
  const buttons = Array.from(group.querySelectorAll<HTMLButtonElement>(":scope > button"));
  const on = buttons.findIndex((b) => b.classList.contains("on"));
  return { buttons, pressed: String(on === -1 ? 0 : on) };
}

function UiChips({ group }: { group: HTMLElement }) {
  const [state, setState] = React.useState(() => readChips(group));
  React.useEffect(() => {
    const watch = new MutationObserver(() => setState(readChips(group)));
    watch.observe(group, { subtree: true, attributes: true, attributeFilter: ["class"] });
    return () => watch.disconnect();
  }, [group]);
  return (
    <ToggleGroup className="ui-chips" aria-label={group.getAttribute("aria-label") || undefined}
      value={[state.pressed]}
      onValueChange={(v) => { if (v.length) state.buttons[Number(v[0])]?.click(); }}>
      {state.buttons.map((b, i) => {
        const count = b.querySelector(".muted")?.textContent;
        const name = count ? (b.firstChild?.textContent || "").trim() : (b.textContent || "").trim();
        return (
          <Toggle key={i} value={String(i)} className="chip">
            {name}{count ? <> <span className="chip-count">{count}</span></> : null}
          </Toggle>
        );
      })}
    </ToggleGroup>
  );
}

function upgradeChips(group: HTMLElement) {
  if (group.dataset.uiDone) return;
  group.dataset.uiDone = "1";
  const host = document.createElement("div");
  host.className = "ui-host ui-host-chips";
  group.after(host);
  group.hidden = true;
  mount(host, <UiChips group={group} />);
}

// ---------- the area dialog (home page) ----------
// Opens over the page with the state and district menus. Saving submits the native form, which
// site.js already handles (saves the area in this browser and loads its prices).
let openAreaDialog: (() => void) | null = null;

function AreaDialog({ form }: { form: HTMLFormElement }) {
  const [open, setOpen] = React.useState(false);
  const state = form.querySelector<HTMLSelectElement>("#area-state")!;
  const district = form.querySelector<HTMLSelectElement>("#area-district")!;
  const note = form.querySelector("p")?.textContent || "";
  const saveLabel = form.querySelector('button[type="submit"]')?.textContent || "OK";
  React.useEffect(() => { openAreaDialog = () => setOpen(true); return () => { openAreaDialog = null; }; }, []);
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Backdrop className="ui-backdrop" />
        <Dialog.Popup className="ui-dialog">
          <Dialog.Title className="ui-dialog-title">{T.set_area}</Dialog.Title>
          <div className="ui-fields">
            <label className="ui-field"><span>{T.choose_state}</span><UiSelect sel={state} label={T.choose_state} /></label>
            <label className="ui-field"><span>{T.choose_district}</span><UiSelect sel={district} label={T.choose_district} /></label>
          </div>
          <Dialog.Description className="muted small">{note}</Dialog.Description>
          <div className="ui-dialog-actions">
            <Dialog.Close className="btn">{T.cancel}</Dialog.Close>
            <button type="button" className="btn primary" onClick={() => { form.requestSubmit(); setOpen(false); }}>{saveLabel}</button>
          </div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

// ---------- "Remove all": a confirm dialog in the page's own words and style ----------
type Ask = { message: string; resolve: (ok: boolean) => void };
let askConfirm: ((message: string) => Promise<boolean>) | null = null;

function ConfirmDialog() {
  const [ask, setAsk] = React.useState<Ask | null>(null);
  React.useEffect(() => {
    askConfirm = (message) => new Promise((resolve) => flushSync(() => setAsk({ message, resolve })));
    return () => { askConfirm = null; };
  }, []);
  const answer = (ok: boolean) => { ask?.resolve(ok); setAsk(null); };
  return (
    <AlertDialog.Root open={!!ask} onOpenChange={(o) => { if (!o) answer(false); }}>
      <AlertDialog.Portal>
        <AlertDialog.Backdrop className="ui-backdrop" />
        <AlertDialog.Popup className="ui-dialog">
          <AlertDialog.Title className="ui-dialog-title">{ask?.message}</AlertDialog.Title>
          <div className="ui-dialog-actions">
            <AlertDialog.Close className="btn">{T.cancel}</AlertDialog.Close>
            <button type="button" className="btn primary" onClick={() => answer(true)}>{T.remove_all}</button>
          </div>
        </AlertDialog.Popup>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}

// ---------- start ----------
declare global {
  interface Window {
    HT?: { confirm: (message: string) => Promise<boolean>; openArea?: () => void };
  }
}

function start() {
  document.querySelectorAll<HTMLSelectElement>('select[data-ui="select"]').forEach(upgradeSelect);
  document.querySelectorAll<HTMLElement>(".chips").forEach(upgradeChips);

  const dialogs = document.createElement("div");
  dialogs.className = "ui-host";
  document.body.appendChild(dialogs);
  const form = document.getElementById("area-form") as HTMLFormElement | null;
  mount(dialogs, <>{form ? <AreaDialog form={form} /> : null}<ConfirmDialog /></>);

  window.HT = {
    confirm: (message) => (askConfirm ? askConfirm(message) : Promise.resolve(window.confirm(message))),
    openArea: form ? () => openAreaDialog?.() : undefined,
  };
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
else start();
