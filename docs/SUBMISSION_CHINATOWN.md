# Counter: a trusted memory for owner-run Chinatown shops

**Track:** Finance Ops · **Repo:** https://github.com/wolfwdavid/treasury-terminal · **Static demo:** https://wolfwdavid.github.io/treasury-terminal/

## Tagline
A phone beside the counter that builds a business history the owners can check in their own language, and answers "Can we afford this order before rent?"

## The problem
"I've been doing this since 1997," one Manhattan Chinatown owner told us. Another told us about opening a second shop in Brooklyn and later closing it. Many of these shops are run by the owners themselves, sometimes a husband and wife, with no checkout system. Sales are often in cash. Buying decisions depend on decades of judgment about quality, color and what customers like. Rent is due on fixed dates. Very little of this is written down, so it is hard to plan cash, explain a shortage, show a lender, or hand the shop to a successor. Asking owners to type everything in English would push the work back onto the people the product is meant to serve.

## What we built
- **Counter history.** Each sale, price inquiry, supplier order and reservation becomes a reviewable event. The event keeps its source, its original wording (Cantonese, Mandarin or English) and an English translation.
- **Nothing is counted twice, nothing is invented.** A price inquiry is not a sale. Replaying the same clip still counts $20 once. A handoff with no audible price goes to a review queue instead of the total. Corrections keep the original record.
- **Answers you can trace.** Ask by voice in Cantonese, Mandarin or English. Money is calculated in deterministic code, and answers come from checked templates in each language. Optional local rephrasing (Gemma 4) is off by default: in testing it kept the right figures but sometimes put them in the wrong place, so owners only see verified wording. Each answer links to the events behind it.
- **One real decision.** "Can I afford a $150 order before Friday's $400 rent?" Starting from $500 cash plus the $20 confirmed sale, the answer is **−$30**, and it explains why the unclear sale was left out. If the opening balance is missing, it asks for it rather than assuming zero.
- **Built on Treasury Terminal,** our engine with a 13-week cash forecast, payables scheduling and data-quality scoring. It adds human approvals and a hash-chained audit trail, with a local Gemma 4 model, so recordings and finances can stay on the owner's device.

## Honest scope
The demo uses a fictional flower shop with staged clips and synthetic numbers, all clearly labelled. Interview findings are qualitative. Capture accuracy, loss reduction, lending outcomes and value to a successor are hypotheses for a pilot to measure with consenting owners. Cantonese and Mandarin each need testing with fluent speakers.

## Why it matters
Over time, an owner-reviewed history can show what sold before a holiday, help explain missing stock without accusing anyone, and give owners records to bring to a lender, a buyer, or whoever opens the shop next. Owners choose what is shared and with whom.

## Tech
FastAPI and plain JS, phone-first. Browser speech for zh-HK, zh-CN and en-US. Gemma 4 runs locally via Ollama (Google DeepMind). The Gemini API is optional. MongoDB Atlas persistence is optional. 145+ automated tests.
