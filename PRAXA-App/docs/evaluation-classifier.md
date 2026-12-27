# Does a neural network sort postings better than the keyword rule?

`scripts/train_classifier.py` - generated; edit the script, not this file.

255 real postings from the public job boards, labelled by a model;
190 trained the network, **65 were held back** and are what is measured here.
A person checked 40 of the labels: the model agreed with them on 40 (100%), and their answer was used where it differed.

| way of deciding | macro-F1 | found | precise | accuracy |
|---|---|---|---|---|
| keyword rule (before) | 89% | 85% | 88% | 88% |
| network alone | 89% | 88% | 85% | 91% |
| **network first, rule as backup** | 83% | 79% | 84% | 86% |

## The decision

The combined way changes macro-F1 by -5 points - not the 2 needed - so **the network is saved switched off** and PRAXA keeps the keyword rule. A result worth stating as it is.

## Per pack (F1 on the held-back postings)

| pack | examples | rule | combined |
|---|---|---|---|
| `devops` | 5 | 57% | 57% |
| `ai_eng` | 6 | 80% | 62% |
| `software_eng` | 10 | 95% | 90% |
| `data_eng` | 6 | 100% | 91% |
| `embedded` | 4 | 100% | 100% |
| `qa_test` | 2 | 100% | 100% |

Not measured - no held-back postings: `automotive_cyber`. The network has nothing to say about these; the keyword rule still handles them.

## What the words mean

- **found** - postings that belong to a pack and were given the right one. A posting
  left unlabelled is hidden from the person whose track it is.
- **precise** - postings given a pack that were given the right one.
- **macro-F1** - per pack, finding its postings without pulling in others; averaged so
  a small pack counts as much as a big one.

## Limits

- The labels are a model's, checked by a person on a sample - not every one.
- 65 test postings is a small sample: a few points either way is noise.
- The postings are one week's worth from three boards; the mix of jobs changes.

## Reproducing this

```powershell
Set-Location backend
python scripts\build_classifier_data.py    # add --email on Supabase; ~$0.06
# check data\eval\classifier\spotcheck.csv
python scripts\train_classifier.py
```
