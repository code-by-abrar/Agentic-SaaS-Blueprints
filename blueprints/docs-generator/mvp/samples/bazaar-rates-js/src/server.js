const express = require('express');
const ratesRouter = require('./routes/rates');

const app = express();
app.use(express.json());

// Liveness check for the load balancer.
app.get('/health', (req, res) => res.json({ ok: true }));
app.use('/rates', ratesRouter);

const PORT = process.env.PORT || 3000;

if (require.main === module) {
  app.listen(PORT, () => console.log(`bazaar-rates listening on port ${PORT}`));
}

module.exports = app;
