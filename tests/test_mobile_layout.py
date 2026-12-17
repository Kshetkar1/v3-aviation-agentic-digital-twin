"""Mobile navigation semantics; actual pixel geometry is checked in-browser."""
from html.parser import HTMLParser
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PageStructure(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.stack, self.nodes, self.navigation, self.metas = [], [], [], []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        node = {"tag": tag, "attrs": dict(attrs), "text": "", "ancestors": list(self.stack)}
        self.nodes.append(node)
        if tag == "meta":
            self.metas.append(node)
        if tag in ("button", "a") and any(n["tag"] == "nav" for n in self.stack):
            self.navigation.append(node)
        if tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i]["tag"] == tag:
                del self.stack[i:]
                break

    def handle_data(self, value):
        for node in self.stack:
            node["text"] += value


class MobileNavigationTests(unittest.TestCase):
    def test_header_moves_workspace_views_into_accessible_overflow_menu(self):
        page = PageStructure((ROOT / "web/index.html").read_text())
        required = {"open-workspace", "open-multiple-runs", "open-research", "open-settings", "open-history"}
        controls = {n["attrs"].get("id"): n for n in page.navigation}
        self.assertTrue(required <= set(controls))
        for key in required:
            node = controls[key]
            self.assertEqual(node["tag"], "button")
            self.assertEqual(node["attrs"].get("type"), "button")
            self.assertTrue(node["attrs"].get("aria-label") or node["text"].strip())
            self.assertTrue(any(n["tag"] == "nav" and n["attrs"].get("aria-label") for n in node["ancestors"]))
        trigger = controls["view-switcher-trigger"]
        self.assertEqual(trigger["attrs"].get("aria-haspopup"), "menu")
        self.assertEqual(trigger["attrs"].get("aria-expanded"), "false")
        self.assertEqual(trigger["attrs"].get("aria-controls"), "view-switcher-menu")
        self.assertTrue(trigger["attrs"].get("aria-label") or trigger["text"].strip())
        menu = next(n for n in page.nodes if n["attrs"].get("id") == "view-switcher-menu")
        self.assertEqual(menu["attrs"].get("role"), "menu")
        self.assertIn("hidden", menu["attrs"])
        for key in ("open-workspace", "open-multiple-runs"):
            self.assertEqual(controls[key]["attrs"].get("role"), "menuitem")
            self.assertTrue(any(n is menu for n in controls[key]["ancestors"]))
        for key in ("open-history", "open-research", "open-settings"):
            self.assertFalse(any(n is menu for n in controls[key]["ancestors"]))
        self.assertNotIn("open-batch", {n["attrs"].get("id") for n in page.nodes})

    def test_viewport_uses_device_width_and_does_not_disable_zoom(self):
        page = PageStructure((ROOT / "web/index.html").read_text())
        viewport = next(n["attrs"]["content"].lower() for n in page.metas if n["attrs"].get("name") == "viewport")
        self.assertIn("width=device-width", viewport)
        self.assertNotIn("user-scalable=no", viewport)
        self.assertNotIn("maximum-scale=1", viewport)

    @unittest.skipUnless(shutil.which("node"), "Node is required for actual menu behavior checks")
    def test_view_menu_keyboard_escape_outside_click_and_selection(self):
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const source=fs.readFileSync('web/app.js','utf8'),start=source.indexOf('const viewMenu ='),end=source.indexOf('function setPage(',start);
assert(start>=0&&end>start);const elements=new Map(),listeners={};let focused=null,navigations=[],prevented=0;
for(const id of ['view-switcher','view-switcher-trigger','view-switcher-menu','open-workspace','open-multiple-runs','open-maha-expectations','open-pranav-expectations','open-jesse-expectations']){
 elements.set(id,{id,hidden:id==='view-switcher-menu',attrs:{},events:{},tabIndex:-1,
  setAttribute(k,v){this.attrs[k]=v;},addEventListener(k,fn){this.events[k]=fn;},focus(){focused=this.id;}});
}
const trigger=elements.get('view-switcher-trigger'),menu=elements.get('view-switcher-menu'),workspace=elements.get('open-workspace'),batch=elements.get('open-multiple-runs');
elements.get('view-switcher').contains=n=>[...elements.values()].includes(n);
const context={state:{page:'workspace'},$:selector=>elements.get(selector.slice(1)),window:{},
 document:{addEventListener(k,fn){(listeners[k]??=[]).push(fn);}},navigatePage:page=>navigations.push(page)};
vm.createContext(context);vm.runInContext(source.slice(start,end),context);
const wiring=source.split('\n').filter(line=>line.includes('addEventListener')&&
 (line.includes('$("#view-switcher')||line.includes('$("#open-workspace")')||line.includes('$("#open-multiple-runs")')||line.includes('viewMenu.open'))).join('\n');
vm.runInContext(wiring,context);
const key=(target,value)=>target.events.keydown({key:value,currentTarget:target,preventDefault(){prevented++;}});
key(trigger,'Enter');assert.equal(menu.hidden,false);assert.equal(trigger.attrs['aria-expanded'],'true');assert.equal(focused,'open-workspace');
key(menu,'ArrowDown');assert.equal(focused,'open-multiple-runs');assert.equal(batch.tabIndex,0);assert.equal(workspace.tabIndex,-1);
key(menu,'ArrowDown');assert.equal(focused,'open-maha-expectations');key(menu,'ArrowDown');assert.equal(focused,'open-pranav-expectations');key(menu,'ArrowDown');assert.equal(focused,'open-jesse-expectations');key(menu,'ArrowDown');assert.equal(focused,'open-workspace');key(menu,'End');assert.equal(focused,'open-jesse-expectations');key(menu,'Home');assert.equal(focused,'open-workspace');
key(menu,'Escape');assert.equal(menu.hidden,true);assert.equal(trigger.attrs['aria-expanded'],'false');assert.equal(focused,'view-switcher-trigger');
key(trigger,' ');assert.equal(menu.hidden,false);for(const fn of listeners.click)fn({target:{id:'outside'}});assert.equal(menu.hidden,true);
key(trigger,'ArrowUp');assert.equal(focused,'open-jesse-expectations');for(const fn of listeners.focusin)fn({target:{id:'outside-focus'}});assert.equal(menu.hidden,true);
trigger.events.click();assert.equal(menu.hidden,false);batch.events.click();assert.deepEqual(navigations,['batch']);assert.equal(menu.hidden,true);assert.equal(focused,'view-switcher-trigger');
trigger.events.click();workspace.events.click();assert.deepEqual(navigations,['batch','workspace']);assert.equal(menu.hidden,true);
assert(prevented>=8);
'''
        result = subprocess.run([shutil.which("node"), "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("node"), "Node is required for actual navigation function checks")
    def test_navigation_changes_only_visible_page_and_retains_drafts(self):
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const source=fs.readFileSync('web/app.js','utf8'),a=source.indexOf('function setPage('),b=source.indexOf('function renderRunHistory(',a);
assert(a>=0&&b>a);const nodes=new Map();
const get=key=>{if(!nodes.has(key))nodes.set(key,{hidden:false,value:'Draft '+key,attrs:{},setAttribute(k,v){this.attrs[k]=v;}});return nodes.get(key)};
const draft={narrative:'Typed observations',history:['Complete history']};let scrolls=0;
const context={state:{page:'workspace',ready:false,drafts:draft},$:get,progressPageChanged:()=>{},closeViewMenu:()=>{},
 window:{location:{hash:'#workspace'},scrollTo:()=>scrolls++,HelpUI:{hide(){}},ResearchUI:{onPage(){}},SettingsUI:{onPage(){}},BatchUI:{onPage(){}}}};
vm.createContext(context);vm.runInContext(source.slice(a,b),context);
const ids={workspace:'open-workspace',batch:'open-multiple-runs',research:'open-research',settings:'open-settings',history:'open-history'};
const input=get('#narrative'),before=input.value;
for(const page of ['batch','settings','history','research','workspace']){
 context.navigatePage(page);
 assert.equal(context.window.location.hash,'#'+page);
 for(const [name,id]of Object.entries(ids)){
  assert.equal(get('#'+name+'-page').hidden,name!==page);
  assert.equal(get('#'+id).attrs['aria-current'],name===page?'page':'false');
 }
 assert.equal(input.value,before);assert.equal(context.state.drafts,draft);
}
assert.equal(scrolls,5);
'''
        result = subprocess.run([shutil.which("node"), "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
