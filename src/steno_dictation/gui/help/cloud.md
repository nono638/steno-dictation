# Cloud script writers (Claude, ChatGPT)

The scripts can be written by **Claude** (from Anthropic) or **ChatGPT** (from OpenAI)
instead of a writer on this computer. A cloud writer replaces Ollama and the script writer
download. It's useful on a computer without a strong graphics card, and the scripts are
often better.

Three things to know first:

- **It needs an API key**: a long password that company gives you, so it can bill you for
  what the app asks it to write. It's separate from a Claude or ChatGPT subscription.
- **It costs a little**: a few cents per script, paid to that company.
- **Your text is sent to that company**: your topic, guidance, words, and source material.
  Your transcripts are never sent. The recordings are still made on this computer, unless you
  rent a GPU.

Renting a whole graphics card from RunPod is different: see **Rent a GPU**, at the top of
the sidebar, and the Help topic *Rented cloud GPUs (RunPod)*.

## Getting a key and adding it

1. Make an API key on the company's website. You'll need an account there with a payment
   method.
   - Claude: console.anthropic.com → API keys
   - ChatGPT: platform.openai.com → API keys
2. Set a monthly spending limit there, so a mistake can't cost much.
3. In the app, go to **Settings → Cloud script writers** (under **Advanced**). Press **Set
   the Claude key…** or **Set the OpenAI key…** and paste it.
4. In **Write script**, pick the writer in the **Writer** list. Cloud writers end in *(cloud)*.

### Or put the key in a file

If pasting into the app doesn't suit you, Setup made a file for it:

    C:\Users\<your name>\AppData\Roaming\steno-dictation\keys.env

(**Settings → Cloud script writers → Open the keys folder** opens that folder, and makes the
file if it's missing. You can also type `%APPDATA%\steno-dictation` in File Explorer's
address bar.)

1. Open **keys.env** in Notepad. The lines starting with `#` explain what to do.
2. Paste the key on a line of its own, with no `#` in front. Either form works:
   `ANTHROPIC_API_KEY=sk-ant-...` or just `sk-ant-...`. The app tells Claude, ChatGPT, and
   RunPod keys apart by how they start.
3. Save it, keeping the name **keys.env** (in Notepad, pick *All files* under *Save as type*
   so it doesn't become keys.env.txt).
4. Open the app. The first time it uses the key, it moves it into Windows Credential Manager
   and takes it out of the file, so it doesn't sit there as plain text.

The file is outside the app's folder and outside your jobs, so it's never in a job you share.
Uninstalling the app asks whether to delete your saved keys too.

## What it costs

The company charges by the amount of text sent and written. A script is a few cents. The
company's website shows your usage and lets you set a limit. The app itself is free either
way.

## Where the key is kept

The key is saved in Windows Credential Manager, the place Windows keeps saved passwords.
Windows encrypts it for your sign-in, so another account on the computer, or a copy of your
files, can't read it. It's never written into a job file, a log, or a problem report, and
it's sent only to the company it belongs to. (Keys saved by earlier versions in a plain text
file move to Credential Manager by themselves the first time they're used.)

## What is sent

To write a script, the app sends that company your topic, any guidance, your required and
forbidden words, your source material, and the writer's instructions. If you make videos
with pictures, the script is also sent so the writer can describe each scene. Nothing else
is sent: no recordings, no transcripts, no grades.

## Keeping the key safe

- Use a separate key for this app, with a spending limit.
- Never paste it into a job file, an email, or a chat.
- If it's ever exposed, cancel it on the company's website right away and make a new one.
