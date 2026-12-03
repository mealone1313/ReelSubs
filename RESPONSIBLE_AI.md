# Responsible AI and Acceptable Use

ReelSubs uses machine-learning systems for speech recognition, speaker
diarization, translation, and subtitle polishing. Model output is
probabilistic: it can be inaccurate, incomplete, biased, or misleading.

## Human oversight

- Review every generated subtitle before relying on or publishing it.
- Check names, facts, speaker labels, timestamps, translations, and background
  or sensitive content.
- Treat approval as a human judgment, not a guarantee of accuracy.
- Do not use model output as the sole basis for high-impact decisions.

ReelSubs pauses after each file and requires the user to approve or delete its
generated SRT. This control does not replace inspection in a subtitle editor.

## Privacy and consent

- Process only media for which you have the necessary permission, ownership,
  and consent.
- Protect personal, confidential, biometric, and sensitive information in
  recordings and subtitles.
- Reference-library entries are stored locally and may contain voice data and
  transcripts. Restrict access to the configuration directory and do not
  upload that directory to GitHub.
- ReelSubs sends subtitle text to the Ollama API configured on the local
  computer. Confirm that your Ollama deployment is local and trusted if your
  media is confidential.
- Hugging Face tokens are credentials. Never commit or publish them.

## Intellectual property

- You are responsible for the rights to process and distribute each recording
  and subtitle.
- Dependencies and downloaded models retain their own licenses, terms, and
  access conditions.
- AI output may resemble material covered by third-party copyright or another
  license. Review output and do not rely on the MIT license for third-party
  media, models, or dependencies.
- Do not commit reference audio, translated corpora, datasets, model weights,
  or third-party assets unless their license and redistribution rights have
  been verified.

## Acceptable use

Do not use ReelSubs to create, promote, support, or facilitate unlawful
content; child sexual abuse material; sexual material made without consent;
terrorist or violent-extremist propaganda; impersonation; privacy violations;
harassment; discrimination; malware; unauthorized access; or intentional
public-interest deception.

These restrictions align with GitHub's Acceptable Use Policies and Synthetic
Media and AI Tools policy. Users remain responsible for complying with local
law and the terms of every service and model they use.

Relevant GitHub policies:

- [GitHub Acceptable Use Policies](https://docs.github.com/site-policy/acceptable-use-policies/github-acceptable-use-policies)
- [GitHub Synthetic Media and AI Tools](https://docs.github.com/site-policy/acceptable-use-policies/github-synthetic-media-and-ai-tools)
- [GitHub Terms of Service, AI Features, Training, and Your Data](https://docs.github.com/site-policy/github-terms/github-terms-of-service#j-ai-features-training-and-your-data)
- [Responsible use of GitHub Copilot Agents](https://docs.github.com/copilot/responsible-use-of-github-copilot-features/responsible-use-of-copilot-coding-agent-on-githubcom)

## AI-assisted development

Portions of ReelSubs' code and documentation may have been produced or revised
with AI-assisted development tools, including GitHub Copilot. AI-generated
suggestions are not inherently error-free, original, secure, or free of
third-party intellectual-property claims. Maintainers review and test changes
before release, and users remain responsible for evaluating the software for
their intended use.

The application icon was created from the maintainer's original concept and
prompts using AI-assisted image generation. This provenance is disclosed so
the asset is not misrepresented as wholly human-drawn or attributed to a
third-party logo.

## Reporting concerns

Do not include secrets, private recordings, personal data, or sensitive model
output in public issues. Use GitHub's private vulnerability-reporting feature
when enabled by the repository, or contact the repository owner privately for
security, privacy, copyright, or policy concerns.
