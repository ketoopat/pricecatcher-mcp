# User testing: Phase 6 stop point

**Goal:** watch 2–3 non-technical people use https://harga-terbuka.pages.dev in **both** languages, and note where they get confused. We're testing the website, not the people.

**Who:** people who shop for a household and don't work in tech or data. At least one should do the tasks in BM and one in English. Different states help (the numbers and shops change by area).

**Time:** about 20–25 minutes each.

**You need:**
- the tester's **own phone** (that's how most visitors will come), with mobile data or Wi-Fi
- this page, printed or on your laptop, and the note sheet at the end (one per tester)
- the task cards (below) printed or on a second screen, in the tester's language. Give them **one card at a time**.

## Before you start

1. Ask if you may take notes. Don't record the screen or their voice unless they agree. Don't write down their name in the notes: use "Tester 1, 2, 3" and only their state and age range.
2. Read them the introduction in their language (card **Intro**).
3. Send them the link (WhatsApp is fine) and let them open it. Don't open it for them.

## While they work

- **Don't help.** If they ask "where do I click?", say "What would you try?" Only step in if they're stuck for about 2 minutes, then note it as "needed help".
- **Don't explain the site** until the end. Each explanation hides a problem we need to see.
- **Ask them to think aloud.** If they go quiet, ask "What are you looking at now?"
- **Write down their exact words** when they're confused or surprised. These are the most useful notes.
- Halfway through, they switch language (task 9). If they started in BM, let them do task 10 in English, and the other way round.

## The tasks (for you: what to watch)

The cards don't use the site's own button names, on purpose. A tester who finds the button without being told is the test.

| # | Task (short) | Done looks like | Watch for |
|---|---|---|---|
| 1 | What is this site for? | Says something like "compare prices of groceries in Malaysia". | Do they think it's official (KPDN's) or a shop? Do they notice "unofficial"? |
| 2 | Chicken price where you live | Picks their state and district, finds the chicken item, reads the typical price (about RM8–9). | Do they pick their area or read the all-Malaysia number? Do they understand **per kg**, not per bird? Do they understand "typical price" and the ⚠ sign? |
| 3 | Cheapest shop near you | Finds the cheapest shops for their district. May use the shop-type filter. | Do they trust it? Do they understand the shop's price is its 28-day price, and what "latest RM… on …" means? |
| 4 | Wet market or supermarket? | Finds the "By type of shop" table on the state page. | Do they find it at all? (It's on the state and all-Malaysia part, not the district.) Do they read "too few shops" correctly? |
| 5 | 4 things together | Adds 4 items to My list (♡) and reads the total under the list. | Do they find ♡? Do they understand the total is "if you paid the typical price", not one shop's bill? What happens if an item has no number in their district? |
| 6 | More expensive lately? | Finds "prices moving" on the home page, or an item's trend. | Do they understand "▲ Up 3.9% vs the 4 weeks before"? |
| 7 | Cooking oil at RM3.20 | Finds the "Fixed prices set by KPDN" box: RM2.50, "Paying more? Report it to KPDN." | Do they find the box? Do they know what to do next? |
| 8 | Send the chicken price on WhatsApp | Uses Share. You receive the message. | Does the message make sense on its own to someone who hasn't seen the site? |
| 9 | Change language and back | Uses EN \| BM in the header. | Do they find it? Do they land on the same page in the other language? |
| 10 | How sure, and where from? | Mentions the number of shops, the date, "unofficial", or opens Methods. | Do they notice the "data as of" date? Does anyone open Methods? Would they trust the number? |

Optional, if time: ask them to save the shop they go to most (☆, My shops) and compare it with the typical price.

## After the tasks

Ask the four questions (cards **After 1–4**). Then you can explain anything they asked about, and thank them.

## Afterwards

- Fill in the note sheet right away, while you remember.
- Bring the notes back here. For each problem we'll decide: change the words (English in `site/strings.csv`, BM redrafted by ILMU through the prompt or style guide), change the page, or leave it. Problems seen by 2 or more testers come first.
- The stop point passes when all testers have done it and the problems found are fixed or consciously left. Record it in PLAN.md under Phase 6, like the earlier stop points.

## Task cards

The BM was drafted by ILMU (ilmu-glm-5.3) and is used as it is. The source is `tasks.csv` in this folder; to redraft: `uv run python scripts/translate_terms.py --file docs/user-testing/tasks.csv --model ilmu-glm-5.3 --all`.

| Card | English | Bahasa Melayu |
|---|---|---|
| Intro | Thank you for helping. We are testing the website, not you: if something is hard, that is the website's fault. Please say out loud what you are thinking as you go. There are no wrong answers. | Terima kasih kerana membantu. Kami sedang menguji laman web ini, bukan menguji anda: jika ada yang susah, itu salah laman web. Sila sebutkan apa yang anda fikirkan semasa anda mencuba. Tiada jawapan yang salah. |
| 1 | Look at the first page for a moment. What do you think this website is for? | Lihat halaman pertama seketika. Apakah tujuan laman web ini, menurut anda? |
| 2 | How much does a whole chicken usually cost where you live? | Berapakah harga biasa ayam bulat di tempat anda tinggal? |
| 3 | Which shop near you sells it the cheapest? | Kedai mana berhampiran anda menjualnya dengan paling murah? |
| 4 | Is chicken usually cheaper at a wet market or at a supermarket? | Adakah ayam biasanya lebih murah di pasar basah atau di pasar raya? |
| 5 | Make a list of 4 things you usually buy. About how much would they cost together where you live? | Buat senarai 4 barangan yang anda biasa beli. Kira-kira berapakah jumlah harganya di tempat anda tinggal? |
| 6 | Has anything become more expensive lately in your state? | Adakah ada sesuatu yang menjadi lebih mahal baru-baru ini di negeri anda? |
| 7 | A shop charged you RM3.20 for a 1 kg packet of cooking oil. Is that the right price? What would you do? | Sebuah kedai mengenakan caj RM3.20 untuk sebungkus minyak masak 1 kg. Adakah itu harga yang betul? Apakah yang akan anda lakukan? |
| 8 | Send the chicken price to me on WhatsApp, as if you were telling a family member. | Hantar harga ayam itu kepada saya di WhatsApp, seolah-olah anda memberitahu ahli keluarga. |
| 9 | Change the website to the other language, then change it back. | Tukar laman web ini ke bahasa yang satu lagi, kemudian tukar semula. |
| 10 | How sure are you about the chicken price? Where do the numbers come from? | Sejauh mana anda pasti tentang harga ayam itu? Dari manakah angka-angka ini datang? |
| After 1 | What was the most confusing part? | Apakah bahagian yang paling mengelirukan? |
| After 2 | Was there a word or number you didn't understand? | Adakah ada perkataan atau nombor yang anda tidak faham? |
| After 3 | Would you use this before going shopping? Why or why not? | Adakah anda akan gunakan laman ini sebelum pergi membeli-belah? Mengapa, atau mengapa tidak? |
| After 4 | If you could change one thing, what would it be? | Jika anda boleh mengubah satu perkara, apakah itu? |

## Note sheet (one per tester)

Tester: ___ · State: ___ · Age range: ___ · Phone: Android / iPhone · Started in: EN / BM · Date: ___

| # | Done / needed help / gave up | Time (min) | Where they got stuck, their exact words |
|---|---|---|---|
| 1 | | | |
| 2 | | | |
| 3 | | | |
| 4 | | | |
| 5 | | | |
| 6 | | | |
| 7 | | | |
| 8 | | | |
| 9 | | | |
| 10 | | | |

After 1 (most confusing): 

After 2 (words or numbers not understood): 

After 3 (would use it? why): 

After 4 (one change): 

Anything else you noticed: 
