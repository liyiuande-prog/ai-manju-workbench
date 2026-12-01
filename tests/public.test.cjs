const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.join(__dirname,'..');

test('public download starts with an empty catalog',()=>{
  const context={window:{}};
  vm.runInNewContext(fs.readFileSync(path.join(root,'frontend/js/story_data.js'),'utf8'),context);
  const data=context.window.MANJU_STORY_DATA;
  assert.equal(data.project.bootstrapOnly,true);
  for(const group of ['characters','scenes','props','videos']) assert.equal(data[group].length,0);
});

test('public README places QQ before the finished example and keeps four image links',()=>{
  const file=path.join(root,'README.md'),text=fs.readFileSync(file,'utf8');
  assert.ok(text.includes('QQ群：1138350290'));
  assert.ok(text.indexOf('QQ群：1138350290')<text.indexOf('成品示例'));
  assert.ok(text.includes('https://b23.tv/HFeTpNA'));
  const images=[...text.matchAll(/!\[[^\]]*\]\(([^)]+)\)/g)].map(match=>match[1]);
  assert.equal(images.length,4);
  for(const image of images) assert.ok(fs.statSync(path.resolve(path.dirname(file),image)).size>1000,image);
});
