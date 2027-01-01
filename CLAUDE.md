# Console messages (`why=` and `show()`)

- Say in a few words what is done, starting with a verb: `Check if “website” is running`. No reasons, reassurance or questions.
- End with what goes through `stdin`, if anything: `Limit the network of “website” (input: network rules)`.
- Reuse the wording of similar messages.

# Other texts (screen, CLI, help, errors)

- Describe, don't write sentences: `Memory limit`, `Stopped “website”`, `Unknown krabice “web”. List with: krabice list`.
- Only yes/no decisions are questions, with the consequences below: `Delete “website”?`
- Leave out reassurance, but never what gets lost or less safe.
- Reuse the wording of similar texts.

# Instructions for agents inside a krabice

- Tell the user about every change to `krabice/image/about.md` or to `about` of a built-in bundle or agent, also in reviews and merges. Show the old and new text.
