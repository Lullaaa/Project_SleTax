# SleTax end-to-end plan (text copy)

_Text extracted from SleTax_End_to_End_Plan.pdf. Tables are flattened; see the PDF for the original layout._


Part 1: What We Are Building and Why
1.1 The goal in one paragraph
SleTax is today a working MVP: one law (the 2016 income tax proclamation), one chat page,
English and Amharic. The next version is a real product. It should know many Ethiopian tax
documents, keep them up to date, answer accurately in English and Amharic, calculate taxes
correctly, and be offered as a website (and later Telegram) with a free demo, accounts, and paid
extras. We will build it in a careful order: first make the AI part trustworthy, then build the product
around it.

1.2 Decisions we have already made
Table 1.1: Decisions so far
Topic

Decision

Order of work

RAG and accuracy first. Full-stack product, deployment and money later

Documents

About 15 official tax documents from the Ministry website (laws, regulations, directives,
amendments)

Amharic

Search in English. Translate the user's question in, translate the answer out. Keep the Amharic law
text stored for display and for a glossary, but do not search on it yet

Accuracy

A separate, planned track with a test set, measured experiments and a release gate

Document
updates

An admin screen protected by a password. Uploads create a draft, which is reviewed and then
published. The site stays online

Back end

Django, with PostgreSQL

Front end

React

Packaging

Docker. Kubernetes only if it is really needed (see Part 9)

Money

Last. Core answers stay free of artificial limits

1.3 Principles that guide every step
1. Measure before and after. We do not say "it feels better". We run the test set and compare

numbers.
2. The law is the source of truth. Every answer must come from a stored document version and

show where it came from.
3. Say "I don't know" when the documents do not say. A wrong confident answer is worse

than no answer.
4. Nothing is deleted, only superseded. Old law versions are kept, so we can roll back and can

answer "what was the rule in 2024?".
5. Keep the AI code separate from the web code. The RAG engine is a plain Python package.

Django, Telegram or a command line can all call it.
6. Small steps, each one finished and tested.

4


1.4 The big picture
Figure 1.1: The two sides of the system
Admin side (updating the law)

User side (asking questions)

Upload a document and choose its category

Question in English or Amharic

Background job: OCR, structure, chunks,
embeddings

Translate to English if needed

Draft version with automatic checks

Search published documents only

Review, run the test set, then Publish

AI answers from the found articles (and
calculators)

Published version goes live instantly

Answer with sources, in the user's language

1.5 The phases at a glance
Table 1.2: Phases and what each one delivers
Phase

Name

What it delivers

Size

0

Preparation

Documents collected, inventory, OCR test, repo reorganized

Small

1

Ingestion

Pipeline that turns any of the documents into clean, structured,
versioned data, plus the password-protected admin screen

Large

2

Retrieval and
Amharic

Search across many documents and versions; Amharic strategies
compared

Medium

3

Accuracy track

Test set, evaluation script, tuning loop, release gate

Large, runs
through
everything

4

Calculators

Data-driven tax calculators with tests

Medium

5

RAG v1 freeze

A tagged version that meets the accuracy targets

Gate

6

Full-stack product

Django back end, React front end, demo mode, accounts

Large

7

Containers and
deployment

Docker, CI/CD, always-on hosting, monitoring, backups

Medium

8

Growth

Telegram, learning platform, reminders, paid plans

Large

Sizes are relative. We will not promise dates, because the speed depends on how many hours per
week you can spend and on what the documents turn out to look like.

5


Part 2: Phase 0, Preparation
2.1 Goal
Know exactly what we are dealing with before writing the big pieces. This phase removes the
biggest unknown: how hard the documents are to read.

2.2 Tasks
1. Collect the documents. Download every tax document you found on the Ministry website

into one folder. Keep the original file names. Do not rename or edit them.
2. Fill in an inventory sheet (a simple spreadsheet), one row per file.
Table 2.1: Inventory sheet columns
Column

Example

File name

tax_admin_983_2016.pdf

Document type

Proclamation, regulation, directive, amendment

Official number and year

983/2016

Language

English, Amharic, or both

Text or scan

Has selectable text? Or pictures of pages?

Pages

85

Amends or replaces

Which other document it changes

Source and date downloaded

mor.gov.et, December 2026

3. OCR bake-off. Pick 3 or 4 representative files (one clean English, one bilingual, one

scanned). For 2 pages of each, type the correct text by hand for the important parts (numbers,
article numbers, a table). Run each candidate tool on those pages and compare: Tesseract with
Amharic and English, a Gemini vision model reading page images, and optionally one paid
document parser. Pick by measured errors, especially in numbers and tables.
4. Reorganize the repository so the RAG code can grow (see Appendix A). Add a tests folder

and a data folder for source files.
5. Start the test set. Write the first 30 questions from the income tax law, with the expected

article and key facts for each. Part 4 explains the format.
6. Pick the database for the vector index (see Part 5) so that later tuning is done on the final

choice.

2.3 Done when
• Every document is listed in the inventory.
• We know which documents need OCR and which do not.
• We have chosen an OCR approach based on measurements.

6


• A first set of 30 test questions exists.

7


Part 3: Phase 1, Document Ingestion
3.1 Goal
Turn any document in the folder into clean, structured, versioned data in the database, with as little
manual work as possible and with automatic checks that tell us when something went wrong.

3.2 The pipeline, step by step
Figure 3.1: The ingestion pipeline
1. Register: type, number, language, dates, what it amends

2. Route: does the PDF have text, or is it scanned?

3. Extract text (direct) or run OCR (scanned)

4. Find the structure: parts, articles, sub-articles, tables

5. Validate: automatic checks on the result

6. Chunk and tag with metadata, then embed and index

7. Draft version, human review, publish

Step 1: Register the document
Every upload creates a record with its category, official number, language, effective date and links
such as "amends Proclamation 979/2016". This record is what the admin screen shows and what
lets us track updates.
Step 2 and 3: Route and read
• If the PDF already contains text, read it directly. This is fast and accurate.
• If it is a scan, convert each page to an image and run OCR.
• Bilingual pages need extra care: detect the language of each block and keep Amharic and

English text apart.
• Keep the original file, unchanged, so we can reprocess later with a better tool.

8


Step 4: Find the structure
Almost all legal documents share the same skeleton: parts, chapters, articles, sub-articles and
tables. We keep one universal structure for all documents, so everything later (search, citations,
calculators) works the same way.
We use a layered approach:
1. First a rule-based parser (the same idea as the income tax parser). It is fast, free and

predictable.
2. Then automatic validation. If it passes, we continue.
3. If it fails, an AI step re-reads only the failing pages and proposes a better split. We validate

again.
4. If it still fails, the pages are flagged for human review. This is the self-adjusting part: cheap

first, smarter only when needed.
Step 5: Validation checks
Table 3.1: Automatic checks
Check

Why it matters

Article numbers run 1 to N with no gaps or repeats

Catches missed or merged articles

No empty article, none suspiciously short or long

Catches broken splits

Article count equals the table of contents count, if there is one

Catches missing sections

Every table has the expected number of rows and numeric columns

Catches OCR damage in rates

Numbers in rate tables read back correctly (spot check by a person)

Wrong rates are the most harmful error

Language of each article matches the document language

Catches mixed-up Amharic and English

Step 6: Chunk, tag, embed
• Keep short articles whole. Split long ones only at clause boundaries.
• Start every chunk with its article title and part, so it keeps its meaning.
• Attach metadata: document, version, article number, sub-article, page, language, effective

date, status.
• Store the Amharic text of the same article next to the English one (not searched, but available

for display and the glossary).
• Optional accuracy booster: for each article, generate a few "questions this article answers",

and index them too. This helps matching everyday wording.

3.3 Amendments and versions
An amendment usually says "Article 11 is deleted and replaced by...". It does not contain the
whole law. So we need two things:
1. Links between documents: "this document amends that one, from this date".

9


2. Rules at answer time: the AI is told that a newer amendment overrides the older text, and the

answer shows both citations.
In a later step we can build fully consolidated texts (the law with all amendments applied), with
human checking. We start with the links and the rule, because they already fix the biggest problem
of the MVP: quoting outdated rates.

3.4 The admin screen (password protected)
Because there is no tax officer yet, the screen is protected by a strong admin password. We use
Django admin, which gives us login, tables, file upload and buttons almost for free. It supports two
simple roles (uploader, publisher). For now they can be the same person.
Table 3.2: What the admin screen does
Feature

Description

Upload

Choose a file and fill in the category fields

Progress

Shows the background job: reading, structure, embedding

Validation report

Green and red checks for the new version

Side by side review

Page image next to the extracted text

Diff

What changed compared with the previous version of the same law

Test set run

Runs the evaluation and shows questions that got worse

Publish and rollback

One click to make a draft live, one click to go back

Audit log

Who uploaded and published what, and when

The site never goes offline for an update. A new upload is a draft. Users keep using the
published version. When we publish, a single database change makes the new version live. If we
change the embedding model, we build a second index in the background and switch when it is
ready.
Safety for the admin area: a long unique password, login attempt limits, and (recommended) a
second step such as an authenticator code. Later, when a real tax expert joins, we require that the
publisher is a different person from the uploader.

3.5 Done when
• All documents in the inventory are ingested as published versions.
• Every document passes the automatic checks, or its failures are reviewed and accepted.
• A rate table from each of three documents was checked by hand against the original.
• We can upload a new version and publish it without taking the site down.

10


Part 4: Phases 2 and 3, Retrieval, Amharic and
the Accuracy Track
4.1 Why these two go together
You cannot improve what you cannot measure. So the accuracy track starts early (Phase 0) and
runs through all later RAG phases. Every change in retrieval or Amharic is accepted or rejected by
the test numbers.

4.2 The test set
A test set is a list of questions with the correct answers written down in advance. We keep it in a
simple file, one question per line. Each question has:
Table 4.1: One test question
Field

Example

id

wh-003

language

en or am

question

What is the withholding rate if the supplier has no TIN?

category

rates, lookup, everyday, multi-article, calculation, out-of-scope, follow-up, amended-law

expected articles

Article 92

must contain

"30%"

must not contain

"2%" as the rate for this case

should refuse

false (true for out-of-scope questions)

Rules for a good test set:
• Start with 100 questions. Grow to 200 or more as documents are added.
• Include about 40 Amharic questions, including casual phrasing. A native speaker must review

them.
• Include questions that need two or more documents, and questions about amended rules.
• Keep 30% as a hold-out set. We never tune against it. It tells us the truth at the end.
• A person with tax or legal knowledge should review the expected answers before we trust the

scores.

11


4.3 What we measure
Table 4.2: Metrics and proposed first targets
Metric

Meaning

Proposed
target

Recall at 5

The right article is among the top 5 found

90% or more

MRR

How high the right article ranks

Track and
improve

Number accuracy

Every number in the answer appears in the sources

100%

Citation validity

Every cited article was really retrieved and supports the claim

95% or more

Faithfulness

No claim without support in the sources

95% or more

Correct refusal

Out-of-scope questions get "not covered"

95% or more

Language correct

Amharic question gets an Amharic answer

100%

Latency and cost

Seconds to first word, cost per question

Track

The targets are proposals. After the first baseline run we adjust them to something realistic and
then raise them step by step. Some checks are done by code (numbers, citations, language).
Faithfulness can be judged by an AI model, but we compare that judge with our own labels on a
sample so we know how far to trust it.

4.4 The tuning loop
1. Run the full test set and save the results.
2. Read the failures and group them by cause.
3. Change one thing.
4. Run again and compare. Keep the change only if the numbers improve and nothing else gets

worse.
5. Write down what we tried and what happened.

For each failure, find the layer: if the right article was not found, fix retrieval. If it was found but
the answer is wrong, fix the prompt or the model.
Experiments to try, in this order:
1. Data quality: parsing, versions, amendment links.
2. Query handling: rewrite follow-up questions ("explain it simpler") into a full question using

the previous message; split broad questions; use the glossary.
3. Retrieval: number of candidates, the reranker, adding neighboring sub-articles and the

definitions article, filtering by published version and date.
4. Generation: the prompt (plain-language and professional styles), a check that every cited

article was really retrieved, and "not enough information" when retrieval confidence is low.
5. Model choice: compare cheaper and stronger models on the same test set.

12


4.5 Amharic: three strategies, one winner
We keep the principle: search in English. But we measure how best to get there.
Table 4.3: Amharic strategies to compare
Strategy

How it works

A. Translate then search

Translate the Amharic question to English, then search (current approach)

B. Direct multilingual search

Embed the Amharic question directly with a multilingual embedding model and
search the English chunks

C. Combined

Run A and B and merge the results

Run all three on the Amharic part of the test set and keep the one with the best recall. Other
Amharic improvements:
• Glossary. A table of English tax terms and their official Amharic equivalents (taken from the

Amharic law text we store). Insert the relevant terms into the translation prompt, so
"withholding" and "TIN" are translated the official way.
• Answer generation. Compare writing the Amharic answer directly from the English sources

against translating a finished English answer.
• Protection. Numbers, percentages and [Article N] citations must stay exactly as they are.
• Review. A native-speaking person should read a sample of Amharic answers regularly.

4.6 Writing style of answers
The current answers adapt to the user without asking who they are. We keep and test this:
• Plain-language style when the user asks to explain, writes casually, or sounds new to the

subject.
• Professional style when the user cites articles or asks for exact rules.
• A test set category checks that "explain simply" really produces shorter, plainer answers than

"what does Article 92 say?".

4.7 Done when
• The test set (100 questions or more) runs with one command and prints a report.
• The baseline and every experiment result are recorded.
• The chosen Amharic strategy is the best measured one.
• Targets in Table 4.2 are reached on the hold-out set, or we have written down why not.

13


Part 5: The Search Index and Data Model
5.1 Where the index lives
We have two choices. We decide before tuning, because search behaves a little differently in each.
Table 5.1: Chroma or PostgreSQL with pgvector
Chroma (now)

PostgreSQL with pgvector (proposed)

Setup

Already working

One more extension to install and learn

Users, documents and vectors

In separate places

In one database

Filters (only published, only current
law)

Possible, less convenient

Normal SQL

Backups

Copy files

Normal database backups

Fits hosts that restart

Awkward

Natural

Keyword search

Separate BM25 in memory

Built in full-text search, or keep BM25

Proposal: move to PostgreSQL. It also becomes the database for the Django product, so we avoid
running two systems. Before committing, check that our hosting plan supports pgvector.

5.2 Core data model
Table 5.2: Main tables
Table

Purpose

Law

One row per law (title, type, official number, language)

LawVersion

A version of a law: effective date, status (draft, published, superseded), source file,
file hash, who uploaded and published

Amendment link

Which version amends or replaces which

Article

Number, title, part, page, English text, Amharic text, version

Chunk

Search text, embedding, keyword data, metadata

RateTable

Tax type, article, valid from and to, brackets (used by calculators)

Glossary

English term, Amharic term, notes

EvalQuestion, EvalRun,
EvalResult

The test set and its results over time

User, Chat, Message

Product data

UsageLog

Tokens, cost and time per question

Plan, Subscription, Payment

Billing (later)

AuditLog

Who did what in the admin area

14


Part 6: Phase 4, Calculators and Tool Use
6.1 The idea
With many documents we cannot hand-write a new calculator for each rule. Instead the calculators
read their numbers from versioned rate tables stored as data. The code is generic. The data
changes when the law changes.

6.2 Generic calculators
Table 6.1: Generic tools
Tool

Used for

Progressive brackets

Employment, rental and individual business income

Flat rate

Company profit, dividends, royalties and similar

Withholding

Rate by payment category and threshold

Turnover tax and VAT

Output minus input and rate lookups, when the documents are added

Penalty and interest

Late payment and filing, when the documents are added

6.3 How a rate table gets into the system
1. The AI reads an article and proposes a structured rate table, with the article number and the

date range.
2. You (or later a tax expert) check it against the original document.
3. We write 3 to 5 test cases with known correct answers for it.
4. It is stored with valid_from and valid_to, so the tool uses the table valid on the date the

user cares about.

6.4 How the AI uses a tool
• The AI chooses the tool and fills in the inputs. The inputs are checked by code. If something is

missing (monthly or yearly income? individual or company?), the AI asks the user.
• The tool does all arithmetic and returns the result with its steps, assumptions, article and law

version.
• The AI explains the result and never calculates by itself.
• If no tool exists for the question, the AI says so instead of guessing.

6.5 Done when
• Employment, rental, business and flat-rate calculators work from stored tables.
• The current (amended) rates and the old 2016 rates both exist with correct dates.
• All stored test cases pass, and a test fails loudly if someone edits a table wrongly.

15


Part 7: Phase 5, The RAG v1 Gate
Before building the product, we freeze the RAG engine as version 1. The gate has a checklist:
• All planned documents are ingested and published.
• The test set (hold-out included) meets the agreed targets.
• Amharic strategy chosen by measurement and reviewed by a native speaker.
• Calculators pass all their tests.
• Usage and cost are logged for every question.
• The engine can be called from a plain Python function, a command line, and a test, with no

web framework involved.
• A short document explains how to add a document and how to run the evaluation.

Tag this in Git. Any later change must pass the same test set before it ships.

16


Part 8: Phase 6, The Full-Stack Product
8.1 Architecture
Figure 8.1: Product architecture
What the user sees

What runs behind

React web app (landing, demo, sign in, chat,
account)

Django API: accounts, demo limits, chats, usage

Streams answers word by word

RAG engine package (the frozen v1)

PostgreSQL with pgvector

Background worker for ingestion jobs

File storage for the source PDFs

8.2 Django
Table 8.1: Django apps
App

Responsibility

accounts

Sign up, sign in, password reset, profile

demo

Anonymous sessions and demo limits

chat

Chats, messages, streaming answers

knowledge

Laws, versions, articles, chunks, glossary, admin review screens

ingestion

Upload, background jobs, validation, publish and rollback

evaluation

Test questions and results, release gate

usage

Token and cost logging, plan limits

billing

Plans, payments (later)

Main API endpoints:

17


Table 8.2: Endpoints
Endpoint

Purpose

POST /api/auth/register and /login

Accounts

POST /api/demo/start

Start a demo session

POST /api/chats

Create a chat

POST /api/chats/{id}/messages (streaming)

Ask a question, get a streamed answer

GET /api/chats

List my chats

GET /api/usage

My usage and limits

GET /api/sources/{chunk}

Show a cited article with its page

8.3 Demo mode
• A visitor chooses Demo on the welcome page and gets an anonymous session.
• Limits are enforced on the server: for example 3 chats and 5 messages per chat, and a limit

per IP address per day.
• A bot check (such as a Turnstile or captcha) protects the start of a demo, because every

question costs money.
• After the limit, a friendly message invites the user to sign up.

8.4 Accounts
• Sign up with email and password, plus optional Google sign in.
• Passwords are stored hashed by Django. Email verification and password reset are included.
• Full-power users get higher limits, saved chats and later their business profile.
• Users can delete their account and their chats.

8.5 React front end
• Tools: Vite, React, TypeScript, Tailwind CSS and a component library such as shadcn/ui,

TanStack Query for data, and react-i18next for English and Amharic interface text, with an
Ethiopic font.
• Pages: welcome (Demo or Sign in), demo chat, sign in and sign up, main chat (sessions,

sources panel, language switch), account and usage.
• Streaming: read the answer as it arrives, the same idea we built in the current version.
• Quality: mobile first, since most users will be on phones. Accessible colors and sizes.

8.6 Done when
• A visitor can try the demo within its limits.
• A user can sign up, sign in and chat with full limits.
• An admin can upload, review and publish a document.

18


• Usage and cost per user are visible.
• Automated tests cover the main flows.

19


Part 9: Phase 7, Docker, Deployment and
Operations
9.1 Docker
Docker puts each part of the system in its own container with its exact versions, so it runs the same
everywhere. We use Docker Compose to start everything together on a laptop or a server.
Table 9.1: Containers
Container

Content

web

Django API (run with an ASGI server so streaming works)

worker

Background jobs for ingestion and embeddings

db

PostgreSQL with pgvector

redis

Job queue and cache

proxy

Reverse proxy with automatic HTTPS (for example Caddy)

frontend

The built React app (or hosted separately as a static site)

9.2 Do we need Kubernetes?
Not at the start. Kubernetes is a system that runs and scales many containers across many servers.
It solves problems we do not have yet: many services, many servers, automatic scaling under
heavy traffic. It also adds a lot of work and cost.
Table 9.2: A sensible path
Stage

Setup

When to move on

1

Docker Compose on one always-on server or a simple
container hosting service

Start here

2

A managed container platform with autoscaling and a
managed database

Traffic grows, or one server is not enough

3

Kubernetes

Several services must scale separately, or a
customer requires it

If you want to learn Kubernetes, run the same Docker images on a free local cluster (minikube or
k3s) as a side exercise. Do not pay for managed Kubernetes before the product needs it.

9.3 Hosting
Prices change, so check the current ones before deciding. In recent comparisons, an always-on
small web service cost roughly 5 to 10 dollars a month, and a small web service plus database
roughly 13 dollars or more. Render's free tier sleeps after 15 minutes and takes about a minute to
wake up, so it is only suitable for demos.

20


Table 9.3: Options
Option

Notes

Render paid instance plus managed Postgres

Simple, same platform as today, no sleeping

A small cloud server (VPS) running Docker Compose

Cheapest per resource, but you manage updates and
backups

Other container platforms (Fly.io, Railway, DigitalOcean
and similar)

Comparable prices, different trade-offs

Proposal: start with an always-on paid instance and a managed database in the region closest to
Ethiopia. Keep everything in Docker so changing provider is easy. The static React site can go on
a free static host with a global CDN.

9.4 Automation and operations
• CI/CD (GitHub Actions): on every change, run unit tests and the evaluation set. Deploy only

if they pass.
• Environments: local, optional staging, production. Secrets only in environment variables,

never in Git.
• Monitoring: error tracking (Sentry), uptime check on a health endpoint, and logs.
• Backups: daily database backups and a copy of all source PDFs, with a restore test.
• Performance: stream answers, cache repeated questions and query embeddings, cap answer

length, use a faster model for translation.
• Cost control: log tokens per question, set daily budget alarms, and move to a paid AI quota

before real users arrive.

9.5 Done when
• One command starts the whole system locally.
• A push to the main branch runs tests and deploys.
• The site is always on, with HTTPS and a custom domain.
• Backups and restore were tried once.

21


Part 10: Phase 8, Growth Features
Table 10.1: Growth features, in a sensible order
Feature

What it adds

Telegram bot

Same RAG engine, new front door. Widely used in Ethiopia

Learning platform

Level check, modules, quizzes, cited lessons, progress saved in the account

Business profile

Describe the business once; get a checklist of taxes that apply

Tax calendar and reminders

Deadlines by Telegram or email

What changed

Compare two versions of a law

Source viewer

Show the page image of the cited article

User feedback

Thumbs up and down, feeding a review queue and the test set

Insights dashboard

Anonymized most-asked questions, showing where the public is confused

10.1 Making money (last)
Core answers are not weakened. We charge for extras:
• Free: cited answers with a daily limit.
• Pro: higher limits, saved business profile, reminders, PDF calculation reports, version

comparison, learning paths.
• Business: team accounts for accountants and an API.

Payments: Chapa is an Ethiopian gateway that settles in birr and supports telebirr, CBE Birr,
M-Pesa and cards, with hosted checkout and webhooks. We did not find built-in automatic
recurring billing, so plans are prepaid monthly or yearly with renewal reminders. We have not
verified whether international gateways can serve an Ethiopian business. A business registration
and clear terms are needed before charging.

22


Part 11: Security, Privacy and Responsibility
• Not official advice. Every answer says it is reference information. The site must not look like

an official Ministry product unless the Ministry agrees.
• Show the version. Answers say which law version and date they use, and the site shows when

the documents were last updated.
• Personal data. Store as little as possible. Tell users not to enter ID numbers or taxpayer

records. The AI service processes questions externally, so state this in a privacy notice. Check
Ethiopia's data protection rules before launch.
• Secrets and access. Keys in environment variables. Strong admin password with login limits

and, ideally, a second step. Audit log for the admin area.
• Abuse control. Rate limits, demo limits, bot checks, and a daily spending cap.
• Review. Before claiming accuracy publicly, a tax or legal professional should review the test

set and a sample of answers.

23


Part 12: Risks and How We Handle Them
Table 12.1: Main risks
Risk

Handling

Amharic or bilingual scans are hard to read

Test OCR in Phase 0; keep human review of numbers

Amendments are complex to combine

Start with links and precedence rules; consolidate later with human
checks

Accuracy gets worse as documents are added

Test set runs on every change; release gate

AI costs grow

Usage logging, caching, limits, budget alarms

Documents are not the latest official versions

Record source and date; ask the Ministry or lawyers to confirm

Legal liability

Disclaimers, version display, expert review, careful wording

Too much work at once

Strict phase order, small finished steps

Free-tier limits slow the work

Batch embedding with pauses; paid quota when needed

24


Part 13: The Order of Work and First Steps
13.1 Order
Phase 0, then 1 and 3 begin together, then 2 and 4, then the gate (5), then the product (6),
deployment (7), growth (8). The accuracy track (Phase 3) never stops.

13.2 First seven days
1. Download all documents into one folder and fill in the inventory sheet.
2. Choose 3 or 4 sample files and prepare the hand-checked pages.
3. Run the OCR bake-off and record the results.
4. Reorganize the repository (Appendix A) and add a tests folder.
5. Write the first 30 test questions and the evaluation script skeleton.
6. Decide Chroma or PostgreSQL with pgvector.
7. Write down the answers: how many hours per week, monthly budget, and who can review

Amharic and tax content.

13.3 Weekly rhythm
• Build one small piece.
• Run the test set.
• Write down what changed and the numbers.
• Commit with a clear message.

25


Appendix A: Proposed Repository Structure
sletax/
rag_core/
ingestion/
retrieval/
answering/
tools/
evaluation/
backend/
frontend/
data/
sources/
eval/
tests/
docker/
docs/
.github/workflows/

# plain Python package, no web framework
# register, route, ocr, structure, validate, chunk
# hybrid search, versions, reranker
# prompts, translation, glossary, streaming
# generic calculators, rate tables
# test set loader, metrics, report
# Django project (accounts, chat, knowledge, ...)
# React app
# original PDFs, never edited
# test questions (JSONL)
# Dockerfiles, compose files
# how-to guides
# CI/CD

26


Appendix B: Plain-Language Glossary
Table B.1: Terms used in this plan
Term

Meaning

RAG

The AI first finds the right text, then answers only from it

Embedding

A list of numbers that stands for the meaning of a text, used for similarity search

Vector database

A database that finds texts with similar meaning

BM25

Keyword search that scores how well words match

Hybrid search

Keyword search and meaning search used together

OCR

Reading text from a picture of a page

Chunk

A piece of a document that is stored and searched

Draft and published
version

A new document version waiting for review, and the one users see

Test set

Questions with correct answers, used to measure quality

Recall at 5

How often the right article is in the top 5 results

Faithfulness

The answer says only what the sources support

Docker

Packaging an app with everything it needs so it runs anywhere

Docker Compose

Starting several containers together

Kubernetes

A system that runs and scales many containers across many servers

CI/CD

Automatic testing and deployment after each change

ASGI

The server type that allows streaming answers in Django

27

