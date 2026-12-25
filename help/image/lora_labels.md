---
id: image.lora_labels
name: LoRA labels
aliases: [base model of a LoRA, look up new LoRAs]
what: "A LoRA's label says which model it was made for. The lists show a LoRA only for the models that can use it."
when: "Use it when a new LoRA is missing from the list of your model."
cost: "The first look-up reads each new file whole, so many large files take a while. Time: not measured."
watch_out: "The look-up asks civitai.com. It sends only a file's hash, a fingerprint of its content: no name, folder or other data."
where: "PC: the LoRA part of the Pipeline tab, Look up new LoRAs and Labels. Phone: under Add a LoRA."
related: [image.model]
checked: "2026-12-24"
---
## Looking up new LoRAs

Press **Look up new LoRAs**. The PC finds every LoRA without a label and asks the service about its hash. When the service knows
the file, the PC writes the model and the trigger words into the info file next to the LoRA. The LoRA file itself is never
changed. **Stop** ends it; labels already written stay.

## When the service does not know it

Such a LoRA stays under **No label yet**. Choose it there. The PC reads the file's own layers and, when they point to one model,
suggests it. Nothing is saved until you agree or choose another model from the list.

## Changing a label

Choose the LoRA, choose the model and save. Beside each label you see where it came from: looked up online, read from the file,
set by hand, or from an info file that was already there. A look-up never replaces a label that is there.

If the file itself names another model than you chose, the app may still refuse it until the two agree.
