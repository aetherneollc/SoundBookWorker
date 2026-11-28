# Purchased packs

Put a pack you bought yourself in `assets/purchased/<pack_id>/`. The folder name is the pack id, in lower snake case. This tree does not pay for packs and does not download paid zips.

Include proof in the same folder:

- `LICENSE.txt`, or the vendor license file from the zip
- a receipt if the zip has no license (`RECEIPT.pdf` or `RECEIPT.txt`)

```
assets/purchased/quaternius_scifi_megakit_full/
  LICENSE.txt
  RECEIPT.pdf
  <zip or extracted files>
assets/purchased/quaternius_ubc_full/
  LICENSE.txt
  <zip or extracted files>
```

Then run:

```
python tools/m7/fetch_assets.py --import-purchased
```

The importer inventories each folder, archives the license or receipt, and skips a pack that has neither. Raw files stay out of any public redistribution zip unless the proof explicitly allows it, such as CC0-1.0. Quaternius packs under QAL v1.0 stay `redistribute_raw: false`.

Do not put card numbers, account passwords, or a full mailbox export in the receipt file.
