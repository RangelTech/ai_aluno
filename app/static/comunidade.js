// contagem regressiva até liberar o próximo mês da trilha
(function () {
  var el = document.querySelector('.com-cont'); if (!el) return
  var alvo = Date.parse(el.getAttribute('data-ate').replace(' ', 'T') + (/[zZ]|[+-]\d\d:?\d\d$/.test(el.getAttribute('data-ate')) ? '' : 'Z'))
  if (isNaN(alvo)) return
  function tic() {
    var s = Math.max(0, Math.floor((alvo - Date.now()) / 1000)), d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60)
    el.textContent = s ? (d ? d + 'd ' : '') + String(h).padStart(2, '0') + 'h ' + String(m).padStart(2, '0') + 'm' : 'agora (recarregue a página)'
  }
  tic(); setInterval(tic, 30000)
})()
