const{test}=require('node:test')
assert=require('assert')
function add(a,b){return a+b}test('add two numbers',()=>{assert.strictEqual(add(2,3),6)})