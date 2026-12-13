// Test del lettore numeri (static/numero.js). Eseguire: node tests/js/test_numero.js
global.window = {}; global.document = undefined;
require('../../static/numero.js');
const L = window.MatterNumero.leggi;
let fail = 0, n = 0;
function ok(inp, opz, atteso){
  n++; const r = L(inp, opz||{});
  const got = r.ok ? r.valore : 'ERR:' + r.codice;
  if (got !== atteso) { fail++; console.log('FALLITO', JSON.stringify(inp), JSON.stringify(opz||{}), '→', got, 'atteso', atteso); }
}
// virgola e punto decimali
ok('650,5', null, 650.5); ok('650.5', null, 650.5); ok('12,5', null, 12.5); ok('1,35', null, 1.35);
ok('0,125', null, 0.125); ok('0.125', null, 0.125); ok(',5', null, 0.5); ok('650,', null, 650);
ok('1234,567', null, 1234.567); ok('12,50', null, 12.5); ok('1,2', null, 1.2);
// interi, spazi esterni
ok('650', null, 650); ok('  650  ', null, 650); ok('0', null, 0); ok('007', null, 7);
// migliaia esplicite con entrambi i separatori
ok('1.250,5', null, 1250.5); ok('1,250.5', null, 1250.5); ok('12.345.678,9', null, 12345678.9);
ok('1.25,5', null, 'ERR:formato'); ok('1,2,3.4', null, 'ERR:formato'); ok('1.2.3,4', null, 'ERR:formato');
// migliaia con separatore ripetuto
ok('1.250.000', null, 1250000); ok('1,250,000', null, 1250000); ok('1.25.000', null, 'ERR:formato');
// ambigui: mai una scelta silenziosa
ok('1.250', null, 'ERR:ambiguo'); ok('2,500', null, 'ERR:ambiguo'); ok('999.999', null, 'ERR:ambiguo');
ok('0,250', null, 0.25); ok('0.500', null, 0.5);
// vuoti
ok('', null, 'ERR:vuoto'); ok('   ', null, 'ERR:vuoto'); ok(null, null, 'ERR:vuoto');
ok('', {vuotoAmmesso:true}, null);
// segni
ok('-5', null, 'ERR:negativo'); ok('-5', {negativoAmmesso:true}, -5); ok('−18', {negativoAmmesso:true}, -18);
ok('+5', null, 5); ok('-0', null, 0); ok('-0,5', {negativoAmmesso:true}, -0.5); ok('--5', null, 'ERR:nonNum');
ok('5-', null, 'ERR:nonNum');
// non numerici
ok('abc', null, 'ERR:nonNum'); ok('12a', null, 'ERR:nonNum'); ok('1 250', null, 'ERR:nonNum');
ok('1e3', null, 'ERR:nonNum'); ok('.', null, 'ERR:nonNum'); ok(',', null, 'ERR:nonNum'); ok('12%', null, 'ERR:nonNum');
ok('Infinity', null, 'ERR:nonNum'); ok('0x10', null, 'ERR:nonNum'); ok('€12', null, 'ERR:nonNum');
console.log(`${n - fail}/${n} casi passati`);
process.exit(fail ? 1 : 0);
