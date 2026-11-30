const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.join(__dirname,'..');

test('public download starts with an empty catalog',()=>{
  const context={window:{}};
  vm.runInNewContext(fs.readFileSync(path.join(root,'story_data.js'),'utf8'),context);
  const data=context.window.MANJU_STORY_DATA;
  assert.equal(data.project.bootstrapOnly,true);
  for(const group of ['characters','scenes','props','videos']) assert.equal(data[group].length,0);
});

test('README and usage show all supplied screenshots and the finished example',()=>{
  for(const doc of ['README.md','docs/USAGE.md']){
    const file=path.join(root,doc),text=fs.readFileSync(file,'utf8');
    const images=[...text.matchAll(/!\[[^\]]*\]\(([^)]+)\)/g)].map(match=>match[1]);
    assert.equal(images.length,4,doc);
    for(const image of images) assert.ok(fs.statSync(path.resolve(path.dirname(file),image)).size>1000,image);
    assert.ok(text.includes('https://b23.tv/HFeTpNA'),doc);
    assert.equal(text.trimEnd().split(/\r?\n/).at(-1),'QQ群：1138350290',doc);
    assert.ok(!text.includes('beifengchuiwoxin'),doc);
  }
});
