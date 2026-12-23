# Using Ollama to write scripts

Ollama is a free program that runs the script writer **on your own computer**. The writer
is the AI that writes your practice scripts from your topic, words, and sources. With
Ollama, nothing you type is sent anywhere, there is nothing to pay, and it works offline
once the writer is downloaded.

You don't use Ollama yourself. It only has to be installed and running. The app talks to it.

## Installing and starting Ollama

1. In **Set up**, press **Get Ollama** (or go to **https://ollama.com/download**) and
   install it like any other program.
2. Start Ollama from the Start menu. It then sits near the clock as a small icon. It
   normally starts with Windows after that.
3. In **Set up**, press **Check again**. The Ollama row should say *Running*.

If the app says Ollama isn't running, start it from the Start menu and try again.

## Getting a script writer

In **Set up**, press **Download** on the **Script writer** row. The app picks the writer
that suits your graphics card and shows the progress. It's a large download (4 to 18 GB),
done once. The app never downloads a writer unless you click.

The writers are Google's Gemma 4 models, in several sizes:

| Your graphics card's memory | Writer | Download | Scripts |
|---|---|---|---|
| 24 GB or more | gemma4:26b | about 18 GB | the best |
| 24 GB or more, more patience | gemma4:31b | about 20 GB | a little stronger, slower |
| 16 to 20 GB | gemma4:26b-a4b-it-qat | about 16 GB | nearly as good; the same writer made smaller |
| 8 to 12 GB | gemma4:e4b-it-qat | about 6 GB | good; need a little more fixing |
| 6 GB, or no NVIDIA card | gemma4:e2b-it-qat | about 4 GB | basic; need more fixing |

## Choosing the writer in the app

In **Write script**, the **Writer** list shows every writer you can use:

- **Automatic (the best writer on this computer)** is the one to leave it on.
- Writers marked *on this computer* run through Ollama. The note under the list says whether
  the chosen one fits your graphics card. One that doesn't fit still works, more slowly.
- **★** marks the recommended one. Greyed-out writers aren't downloaded yet, or need a key.
- Writers marked *(cloud)* are Claude and ChatGPT. See *Cloud script writers*.

## Getting another writer

Set up downloads the writer that suits this computer. To add a different one (a bigger
Gemma, say), open a Command Prompt window (Start menu, type *cmd*) and type one line:

```
ollama pull gemma4:26b
```

Use the name from the table above. When it finishes, press **Check again** in Set up. The
new writer appears in the **Writer** list in Write script. Any writer Ollama has can be picked
there. The app is tested with Gemma 4.

## Online writers and the Allow switch

Ollama can also pass your text to *online* writers that run on Ollama's servers instead of
your computer. They show in the list as *(online)*. Because your topic, words, and sources
would leave this computer, the app refuses them unless you turn on **Allow Ollama's online
writers (your text leaves this computer)**. It's in Write script: turn on **More options**, press
**Options…**.

## The writer's options

Write script → **More options** → **Options…** has settings that rarely need changing:

- **Let the writer think first (slower, rarely needed)**: some writers can reason before
  they write. It's off because it adds time and seldom improves a script.
- **Allow Ollama's online writers**: see above.
- **Server address (only if the writer runs on another computer)**: leave it empty when
  Ollama runs on this computer. If Ollama runs on another computer on your network, put its
  address here, for example `http://192.168.1.20:11434`.
- **Repeat number (seed)**: the same number and the same settings give the same scripts
  again. Change it to get different ones.

## If something's wrong

- **Ollama isn't running**: start Ollama from the Start menu, then press **Check again** in
  Set up.
- **The writer isn't downloaded yet**: download it in Set up.
- **Writing is very slow**: the writer probably doesn't fit in the graphics card's memory
  next to other programs. Close games, video editors, and other AI programs, or pick a
  smaller writer. The Write script page warns you when that's likely.
- **No NVIDIA graphics card**: a writer still runs, on the processor, at minutes per script.
  A cloud writer is the faster choice.

## Remember

Scripts are written by an AI. Facts, names, dates, and legal procedure are **not checked**.
Treat them as practice material, not as a reference. See *About AI-written scripts*.

## For the curious

- **What Ollama is underneath.** The writer is a *language model*: a very large file of
  numbers that has learned from text how to continue writing. Ollama loads that file into
  the graphics card's memory and passes the app's requests to it. Ollama listens only on
  this computer, at `http://127.0.0.1:11434`.
- **Room for long requests.** A writer can only read so much text at once. Ollama's usual
  limit would quietly cut off a long request, so the app sets the limit to fit each one.
- **One at a time.** The app keeps the writer loaded while it writes all the scripts, then
  closes it before the voices start, so the graphics card holds one big program at a time.
  Stopping a run closes it too.
- **How much is on the graphics card.** In a Command Prompt, `ollama ps` shows how much of a
  loaded writer is on the graphics card and how much spilled over to the processor.
- **Another address.** The app also honors the `OLLAMA_HOST` setting of Windows, if you use
  it.
- **LM Studio or llama.cpp.** These can stand in for Ollama through a job file (provider
  *openai*, with the server's address, for example `http://127.0.0.1:1234/v1`). No key is
  needed for a server on this computer. Your OpenAI key is only ever sent to OpenAI, never
  to another address.
