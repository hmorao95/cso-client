# Test fixtures: source and licence

The JSON files in this folder are answers of the PxStat JSON-RPC API of the
Central Statistics Office (CSO), Ireland (`https://ws.cso.ie/public/api.jsonrpc`),
recorded on 11 December 2026 and stored as compact JSON.

Source: Central Statistics Office, Ireland (CSO), <https://data.cso.ie/>.
Licence: [Creative Commons Attribution 4.0](https://creativecommons.org/licenses/by/4.0/)
(CC BY 4.0), as stated in the CSO's copyright and reuse policy
(<https://www.cso.ie/en/aboutus/whoweare/copyrightpolicy/>, read 11 December
2026). Every table used here names the CSO as its copyright holder.

Changes made (as CC BY 4.0 asks us to indicate):

| File | Request | Changes |
|---|---|---|
| `dataset_msa03.json` | `ReadDataset`, table MSA03 (Services Index, annual), whole table | `extension.contact` replaced by placeholders |
| `dataset_cpm01_slice.json` | `ReadDataset`, table CPM01 (Consumer Price Index), 2 statistics x Jul-Dec 2025 x 2 commodity groups | `extension.contact` replaced |
| `metadata_cpm01.json` | `ReadMetadata`, table CPM01 | `extension.contact` replaced; the month dimension cut to 2024-2025 (`size` adjusted) |
| `search_cpi.json` | `Navigation_API.Search` for "consumer price index" | 3 of 61 results kept; each `period` list cut to its first and last two labels |
| `collection_recent.json` | `ReadCollection` since 2026-12-11 | 3 of 17 items kept (CSO tables) |
| `error_method.json` | an unknown method | none |
| `result_null.json` | `ReadDataset` for the unknown table NOPE99 | none |

The contact blocks named a CSO statistician with an e-mail address and phone
number; they were replaced so that no personal details are kept. The values
and labels are otherwise unaltered. These files serve the tests only and are
not part of the published package.
