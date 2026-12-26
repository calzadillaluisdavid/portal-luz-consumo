(() => {
  const eur = new Intl.NumberFormat('es-ES', {
    style: 'currency',
    currency: 'EUR',
  });

  function getMadridHour() {
    const str = new Intl.DateTimeFormat('en-GB', {
      timeZone: 'Europe/Madrid',
      hour: '2-digit',
      hourCycle: 'h23',
    }).format(new Date());
    return parseInt(str, 10) % 24;
  }

  async function init() {
    let pvpc;
    try {
      const res = await fetch('/static/pvpc.json');
      pvpc = await res.json();
    } catch {
      return;
    }

    const currentHour = getMadridHour();
    const hourData = pvpc.horas.find((h) => h.hora === currentHour) || pvpc.horas[0];

    // 1. Actualizar marcador en vivo y resaltar hora actual en portada
    const nowTramo = document.getElementById('now-tramo');
    const nowPrice = document.getElementById('now-price');
    const nowBadge = document.getElementById('now-badge');

    if (nowTramo && nowPrice && nowBadge && hourData) {
      nowTramo.textContent = hourData.tramo;
      nowPrice.innerHTML = `${hourData.precio.toFixed(4)} <small>€/kWh</small>`;
      nowBadge.textContent = `Hora ${hourData.nivel_texto}`;
      nowBadge.className = `status-pill status-${hourData.nivel}`;
    }

    const barEl = document.querySelector(`.bar-col[data-hour="${currentHour}"]`);
    if (barEl) barEl.classList.add('is-now');

    const rowEl = document.querySelector(`tr[data-row-hour="${currentHour}"]`);
    if (rowEl) rowEl.classList.add('row-now');

    // 2. Calculadora de electrodomésticos (si estamos en una página de consumo)
    const form = document.getElementById('appliance-calc');
    if (!form) return;

    const preset = document.getElementById('preset-select');
    const wattsIn = document.getElementById('watts-input');
    const hoursIn = document.getElementById('hours-input');
    const daysIn = document.getElementById('days-input');

    const nowHourLabel = document.getElementById('calc-now-hour');
    if (nowHourLabel && hourData) nowHourLabel.textContent = hourData.etiqueta;

    function recalc() {
      const watts = Math.max(0, parseFloat(wattsIn.value) || 0);
      const hours = Math.max(0, parseFloat(hoursIn.value) || 0);
      const days = Math.max(0, parseFloat(daysIn.value) || 0);

      const kwhDay = (watts / 1000) * hours;
      const costNow = kwhDay * hourData.precio;
      const costMin = kwhDay * pvpc.min.precio;
      const costMax = kwhDay * pvpc.max.precio;
      const costMonth = kwhDay * days * pvpc.media;
      const savingMonth = Math.max(0, (costMax - costMin) * days);

      document.getElementById('cost-now').textContent = eur.format(costNow);
      document.getElementById('cost-min').textContent = eur.format(costMin);
      document.getElementById('cost-max').textContent = eur.format(costMax);
      document.getElementById('kwh-day').textContent = `${kwhDay.toFixed(2)} kWh`;
      document.getElementById('cost-month').textContent = `${eur.format(costMonth)}/mes`;
      document.getElementById('saving-month').textContent = `${eur.format(savingMonth)}/mes`;
    }

    preset.addEventListener('change', () => {
      wattsIn.value = preset.value;
      recalc();
    });

    form.addEventListener('input', recalc);
    recalc();
  }

  init();
})();
