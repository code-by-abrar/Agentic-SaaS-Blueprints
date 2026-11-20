// Rates are kept in memory and reset when the server restarts.
const rates = new Map();

const UNIT_TO_KG = { kg: 1, maund: 40, seer: 0.933 };

/**
 * Normalise an item name: lower case, trimmed, single spaces.
 * @param {string} name
 * @returns {string}
 */
function normalizeItem(name) {
  return String(name).trim().toLowerCase().replace(/\s+/g, ' ');
}

function toPerKg(price, unit) {
  const kg = UNIT_TO_KG[unit];
  return kg ? Math.round((price / kg) * 100) / 100 : null;
}

function listRates() {
  return [...rates.values()].sort((a, b) => a.price - b.price);
}

function findRate(item) {
  return rates.get(normalizeItem(item)) || null;
}

/**
 * Add or replace the rate for one item. Prices are in rupees.
 */
function saveRate({ item, price, unit }) {
  const rate = { item: normalizeItem(item), price, unit, perKg: toPerKg(price, unit), updatedAt: new Date().toISOString() };
  rates.set(rate.item, rate);
  return rate;
}

module.exports = { normalizeItem, toPerKg, listRates, findRate, saveRate };
