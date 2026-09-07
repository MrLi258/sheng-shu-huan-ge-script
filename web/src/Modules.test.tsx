import {expect,test} from 'vitest';
import {currentDebugNode} from './Modules';

test('当前调试节点按活动调用帧恢复且不复用已结束节点',()=>{
  const snapshot={sequence:8,frames:[{task_id:'caller',workflow:'main',frame_id:'root'},{task_id:'shared',workflow:'child',frame_id:'child'}],latest:{'node-before':{task_id:'caller',workflow:'main',frame_id:'root',node_id:'call'}},qualified_nodes:{
    parent:{task_id:'caller',workflow:'main',frame_id:'root',node_id:'call',state:'node-before'},
    child:{task_id:'shared',workflow:'child',frame_id:'child',node_id:'read',state:'paused'},
  }};
  expect(currentDebugNode(snapshot,'paused')).toMatchObject({task_id:'shared',workflow:'child',frame_id:'child',node_id:'read',state:'paused'});
  snapshot.qualified_nodes.child.state='node-after';
  expect(currentDebugNode(snapshot,'running')).toBeUndefined();
  expect(currentDebugNode({...snapshot,latest:{'node-failed':{task_id:'shared',workflow:'child',frame_id:'child',node_id:'read'}}},'failed')).toMatchObject({node_id:'read',state:'node-failed'});
});
