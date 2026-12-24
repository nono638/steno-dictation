# Rented cloud GPUs (RunPod)

Making recordings works best with a powerful NVIDIA graphics card (a GPU). If your computer doesn't
have one, or has a slow one, you can rent one over the internet from **RunPod**, a cloud
company, by the second. The app does the renting for you: you only make a RunPod account,
add credit, and paste a key into the app.

Everything about it is on one page: **Rent a GPU**, at the top of the sidebar (under Set up
and Quick start). It shows your status at a glance and walks you through five steps.

## What runs where

| | Where |
|---|---|
| Recording the voices, and checking their pace | the rented GPU |
| Writing the scripts | **not** the rented GPU: Claude or ChatGPT (your own key), or Gemma on this computer |
| Pacing, MP3s, videos and their pictures, grading, progress | this computer |

A rented GPU uses the Qwen3-TTS voices, the app's usual ones. The recordings are as good as
ones made on your own graphics card.

## Making recordings on it

1. Connect your account (below).
2. In step 5, **Generate audio/video**, set **Where** to **On a rented GPU (RunPod)**.
   Under it is a rough cost. The choice is yours, for every job: opening someone else's job
   file never switches it on.
3. Press **Make recordings**. The app says what it may cost and asks first.

The bar at the bottom shows when the GPU is starting and about what the run has cost so far.
**Stop** stops the rented GPU's work too. Parts already made are kept, so the next run picks
up where this one stopped and doesn't pay for them again.

Passing trouble (a GPU that stops, a lost piece of work, a short break in your connection) is
tried again once by itself. If no GPU of your kind is free for ten minutes, the app allows the
faster kinds too, up to $1.34 an hour; if there's still none, it stops and says so.

## How long it takes

Expect to wait **about 10 to 20 minutes** for a 5-minute dictation. The first 5 minutes or
so are RunPod copying the app's programs to a computer with a free GPU, which isn't charged. A
second dictation right after the first is quicker.

We've made the same recording, a minute and a half long, on two different days (December 2026). Each
time it took 7 to 8 minutes, most of it waiting for that copy. We haven't tried a longer one yet.
Slower cards, and busy times at RunPod, take longer.

## What it costs

- **You pay RunPod, from your own credit.** Credit is prepaid, like a gift card: you add it
  on RunPod first. When it runs out, renting stops and nothing more is charged (unless you
  turned on RunPod's auto-pay, which adds credit from your card). This app never sees your
  payment details.
- **Usually well under a dollar of credit per dictation.** Those two short recordings cost
  about 3 cents each, and the app shows an estimate before each run. You pay by the second, only
  while the GPU works.
- **Prices change.** The per-hour prices in the app are RunPod's from December 2026. Before
  you start, check today's on RunPod's pricing page (runpod.io/pricing; **Rent a GPU →
  Open RunPod's pricing page** opens it).
- **The app has its own monthly limit** too (step 5 on Rent a GPU). The usual choice stops
  at $10 a month. Before each piece of work the app checks what it has spent this month, and
  gives the work no more time than the money left pays for.
- **What you've spent** is on Rent a GPU, under At a glance: this month and the last run. The
  app counts it itself, a little on the high side, because RunPod's own history lags behind.
  RunPod's billing page has the figures you're billed by. The limit counts only what this copy
  of the app spends: not other computers, and nothing you start yourself on RunPod.

## Does it keep charging when I'm done?

Not for what this app rents. The app uses only RunPod's *Serverless* GPUs, set up so RunPod
turns the GPU off by itself 30 seconds after its last job, even if this app or your computer
is closed. The app never keeps a GPU waiting, never rents more than one at a time (unless you
raise that under More options), and gives every job a time limit, so a stuck GPU is stopped.

If a run is stopped, fails, or the computer loses power, its work on RunPod is cancelled: right
away if possible, otherwise the next time the app starts.

**Anything you start yourself on RunPod's website** (a *Pod*, for example) is different: it
keeps costing until you stop it there. To check, open RunPod's console
(console.runpod.io) and look at **Pods** and **Serverless**. **Rent a GPU → At a glance**
also warns when something on your account is running.

## What is sent to RunPod

The script text, the voice samples, and the finished audio (to check its pace). Never your
graded transcripts or your grades. RunPod keeps each finished piece for about 30 minutes so the
app can fetch it. Your key is never sent to the rented GPU. RunPod bills you directly; this app
never sees your payment details, and you're responsible for what your account is charged.

## Connecting your account

On **Rent a GPU**, work down the five steps:

1. **Make an account** at runpod.io and add credit. $10 is plenty to start.
2. **Make an API key**: on RunPod's **Credentials** page, under **API Keys**, press
   **Create API Key**. Name it *Steno Dictation*, and turn on these permissions:
   - **Serverless endpoints**: Read/Write (to send work to the rented GPU). Read Only isn't
     enough, and neither is choosing certain endpoints: the app makes its own.
   - **REST API**: read and write (to set it up so it turns itself off, and to remove it)
   - **GraphQL API**: read (to show your credit in the app)
3. **Paste the key**: press **Connect my RunPod account**, paste the key (RunPod shows it
   only once), and press **Check and save**. Checking rents nothing and costs nothing.
4. **Test the connection** whenever you like: it shows whether the key still works and how
   much credit is left.
5. **Choose how to use it**: press **Use sensible defaults**, or pick below.

An *API key* is a long password that lets one app use your account. The app saves it in
Windows Credential Manager, encrypted by Windows for your sign-in only, and sends it only to
RunPod. It's never put in a job file.

## The choices

**Use sensible defaults** is right for almost everyone:

| Choice | Sensible default | What it means |
|---|---|---|
| GPU | Cheapest that works (16 GB) | All kinds make the same recordings; faster ones finish sooner and cost more per hour |
| Monthly limit | $10 a month | The app stops renting once this much is spent in a month |

**More options** has three expert settings: how soon the GPU turns off when idle (30
seconds), the most GPUs at once (1), and the longest one job may run (30 minutes).

Before a run that rents a GPU, the app asks first, reminding you that it costs credit. Tick
**Don't ask again** if you'd rather not be asked.

## Stopping for good

1. On **Rent a GPU**, press **Remove everything this app made on RunPod**. It deletes only
   what this app set up; nothing else on your account is touched.
2. On RunPod's API Keys page, delete the *Steno Dictation* key.

Any credit left stays in your RunPod account.

## If something goes wrong

- **"RunPod didn't accept the key"**: copy it again from RunPod, or make a new one.
- **"The key works, but it's missing a permission"**, or **"may not send work"**: on RunPod's
  Credentials page, under API Keys, press the pencil beside the key, turn on the permissions
  listed above, and press **Update**. The key stays the same, so there's nothing to paste again.
- **"The app couldn't reach RunPod"**: check your internet connection.
- **"RunPod is busy"**: wait a few minutes and try again.
- **"Your RunPod account is out of credit"**: add credit on RunPod's website.
- **"The monthly limit for rented GPUs is reached"**: the app stopped itself. Raise the limit in
  step 5 on Rent a GPU, or wait for next month.
- **"No rented GPU is free right now"**: every kind the app can use is taken. Try again later.
- **The first start takes very long**: the first time (and after an app update), RunPod copies a
  large program to the machine. That copying isn't normally billed; loading it is.
