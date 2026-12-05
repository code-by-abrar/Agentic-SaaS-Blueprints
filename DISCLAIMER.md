# Disclaimer

Please read this before using anything in this repository.

## For learning and prototyping

The blueprints and MVPs in this repository are **educational material**. They show how agentic AI products can be designed and built. They are **not production-ready** and are not a finished or supported product.

Each MVP deliberately leaves out things a real product needs, for example: user login and roles, rate limiting, multi-tenant isolation, encrypted secrets management, backups, monitoring, and a security review. The blueprint documents describe these parts; the MVP code does not implement them.

## Written with AI help

Much of this repository (documents, code, tests and sample data) was written with the help of an AI coding assistant (Claude) and checked by automated tests. It has not been independently audited. The MVPs pass offline tests that use a fake model; not every MVP has been run end to end against the live API or built with Docker in every environment.

Before you rely on any part of it, read it and verify it yourself: the code, the security advice, the cost figures and any facts about laws, prices, APIs or products. Treat it as a starting point, not as reviewed expert work.

## No warranty

Everything here is provided **"as is", without warranty of any kind**, as stated in the [LICENSE](LICENSE). You use it at your own risk. The authors and contributors are not liable for any loss or damage that comes from using it.

## AI output can be wrong

AI models can produce answers that sound confident and are wrong. Anything an agent built from these blueprints says or does must be checked by a person before it affects money, health, legal rights, safety or someone's livelihood. The blueprints keep a human in the loop for these decisions on purpose; keep it that way.

## Not professional advice

Some blueprints cover areas such as health (clinic assistant), farming (crop advice), law (contract review) and money (refunds, finance tracking). Research reports (deep research agent) summarise web pages, which can be wrong, out of date or one-sided, whatever the topic. Nothing in this repository is medical, agricultural, legal, financial or any other professional advice. Products built from these blueprints must make that clear to their users and involve qualified professionals where the law or common sense requires it.

## Costs and prices are estimates

Cost figures (LLM tokens, cloud hosting, pricing suggestions) are rough estimates based on stated assumptions and prices at the time of writing. Prices change. Measure your own usage and check current prices before you make business decisions.

You are responsible for the costs of any API keys and cloud accounts you use with this code. Set spending limits on those accounts.

## Your legal responsibilities

If you build a real product from a blueprint, you are responsible for complying with the laws where you and your users are, including data protection, privacy, consumer protection, and any industry rules (for example health or financial regulation). Get proper advice for this.

## Sample data is fictional

Companies, people, orders and emails in sample data (such as "Acme Store" and `@example.com` addresses) are made up. Any resemblance to real ones is a coincidence.

The Farmer Crop Advisor's crop guide (`blueprints/farmer-crop-advisor/mvp/data/crop_guide.json`) is sample text written for the demo. No agronomist has reviewed it, and it is not complete. Don't use it to decide how to treat a real crop.

## Trademarks

Product and company names mentioned here (for example Claude, Shopify, WooCommerce, WhatsApp, Zendesk, Intercom, AWS) belong to their owners. Mentioning them does not mean they endorse or are affiliated with this project.
