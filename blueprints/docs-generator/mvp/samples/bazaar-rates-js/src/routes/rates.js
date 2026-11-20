const express = require('express');
const { listRates, findRate, saveRate } = require('../lib/rates');
const { requireAdminKey } = require('../lib/auth');

const router = express.Router();

// Today's rates for every item, cheapest first.
router.get('/', (req, res) => {
  res.json(listRates());
});

// One item's rate, for example /rates/tomato
router.get('/:item', (req, res) => {
  const rate = findRate(req.params.item);
  if (!rate) return res.status(404).json({ error: 'Unknown item' });
  res.json(rate);
});

// Add or update an item's rate. Needs the X-Admin-Key header.
router.post('/', requireAdminKey, (req, res) => {
  const { item, price, unit } = req.body || {};
  if (!item || typeof price !== 'number' || price <= 0) {
    return res.status(400).json({ error: 'Send item, a positive price and a unit (kg, dozen or piece)' });
  }
  res.status(201).json(saveRate({ item, price, unit: unit || 'kg' }));
});

module.exports = router;
