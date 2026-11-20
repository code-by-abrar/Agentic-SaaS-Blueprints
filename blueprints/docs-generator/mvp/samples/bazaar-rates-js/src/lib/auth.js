const config = require('../../config/dev');

/**
 * Express middleware: lets the request through only with the right X-Admin-Key header.
 */
function requireAdminKey(req, res, next) {
  const expected = process.env.RATES_ADMIN_KEY || config.adminToken;
  if (req.get('X-Admin-Key') !== expected) {
    return res.status(401).json({ error: 'Wrong or missing X-Admin-Key' });
  }
  next();
}

module.exports = { requireAdminKey };
