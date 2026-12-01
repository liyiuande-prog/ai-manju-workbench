// Reuse the exact workbench builders on the server; no second workflow implementation.
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const input=JSON.parse(fs.readFileSync(0,'utf8'));
const context={window:{MANJU_BRIDGE:true,MANJU_STORY_DATA:input.catalog},console:{warn(){}},Map,URL,Date,AbortController,AbortSignal,setTimeout,clearTimeout,setInterval,Math};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/js/qwen_workflow.js'),'utf8'),context);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/js/app.js'),'utf8'),context);
const api=context.window.MANJU_BRIDGE_API;
Object.assign(api.state.settings,input.settings || {});
api.initAllItems();Object.assign(api.state.items,input.items || {});
const card=api.getCardCatalog(input.cardId);
if(!card)throw new Error('Card not found');
const item=api.state.items[input.cardId];
const previous=api.getPrevVideoCard(card.id);
const prompt=input.previousFrame&&previous?api.buildChainedVideoPrompt(item.prompt,previous):item.prompt;
const graph=card.group==='videos'?api.buildMinimaxH3Workflow(card,item,input.references || [],prompt,input.previousFrame || null,api.state.settings):api.buildQwenImageWorkflow(card,item);
process.stdout.write(JSON.stringify({graph,snapshot:api.createGenerationSnapshot(card,item,graph,input.pins || [],input.previous || null,api.state.settings)}));
