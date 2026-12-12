# Repository Coverage

[Full report](https://htmlpreview.github.io/?https://github.com/geoff-davis/aiogzip/blob/python-coverage-comment-action-data/htmlcov/index.html)

| Name                                  |    Stmts |     Miss |   Branch |   BrPart |      Cover |   Missing |
|-------------------------------------- | -------: | -------: | -------: | -------: | ---------: | --------: |
| examples/concurrent\_jsonl\_ingest.py |      355 |       39 |       90 |       17 |     86.52% |49-\>exit, 170, 220, 229, 250-\>245, 284-\>288, 287, 290, 311, 317, 384, 386, 422-\>exit, 452-453, 463-464, 481-493, 569, 572-\>580, 584-595, 599-605, 616-623 |
| examples/fragmented\_transport.py     |      326 |       69 |       62 |       10 |     78.09% |43-\>exit, 45-\>exit, 49-\>exit, 84, 99-101, 107, 134, 194, 201, 256, 260-261, 293-295, 315, 340, 369-373, 408-458, 462-470, 474-479, 487-489 |
| src/aiogzip/\_\_init\_\_.py           |       63 |        0 |       22 |        6 |     92.94% |134-\>exit, 156-\>exit, 175-\>exit, 236-\>exit, 258-\>exit, 277-\>exit |
| src/aiogzip/\_\_main\_\_.py           |       86 |        4 |       22 |        2 |     94.44% |34, 117, 120-121 |
| src/aiogzip/\_binary.py               |     1390 |       56 |      590 |       52 |     94.34% |162, 176, 591, 670, 672-\>699, 754, 813, 822-\>824, 832, 835, 839-\>841, 842, 969, 978, 1023, 1112-1116, 1270, 1272, 1274, 1287-1292, 1297-\>1299, 1362, 1402, 1476, 1636, 1641, 1655, 1867-\>exit, 1909-\>1912, 1919, 1921-\>exit, 1982-\>1985, 1985-\>exit, 2058, 2079-\>2081, 2096, 2101, 2132-\>2144, 2160-\>exit, 2193-\>2195, 2208, 2236-\>2242, 2274-\>2276, 2292, 2301-2303, 2344, 2352-\>exit, 2376, 2388-2395, 2448, 2454-\>2456, 2496-2501, 2517-\>2520, 2531-2534, 2572, 2597-\>exit |
| src/aiogzip/\_codec\_async.py         |      144 |        1 |       34 |        0 |     99.44% |       243 |
| src/aiogzip/\_codec\_buffer.py        |      231 |        6 |       90 |        8 |     95.64% |28, 73-\>exit, 116, 118, 133, 137, 216, 297-\>exit |
| src/aiogzip/\_common.py               |      232 |        7 |      126 |        9 |     95.53% |173, 176, 188-190, 199-201, 328, 425-\>exit, 432-\>exit, 439-\>exit, 440-\>exit, 441-\>exit, 454-\>exit |
| src/aiogzip/\_engine.py               |      126 |       17 |       64 |       13 |     82.11% |48, 93, 97, 104, 111-113, 116, 119-121, 168, 187, 199, 215, 228, 284 |
| src/aiogzip/\_gzip\_header.py         |      215 |        1 |       90 |        1 |     99.34% |        77 |
| src/aiogzip/\_inspection.py           |      105 |        2 |       28 |        3 |     96.24% |148, 164, 177-\>179 |
| src/aiogzip/\_iterable\_reader.py     |      121 |        0 |       54 |        1 |     99.43% | 226-\>228 |
| src/aiogzip/\_metadata.py             |       10 |        0 |        0 |        0 |    100.00% |           |
| src/aiogzip/\_oneshot.py              |       37 |        0 |       10 |        0 |    100.00% |           |
| src/aiogzip/\_opening.py              |       97 |        2 |       38 |        2 |     97.04% |  128, 130 |
| src/aiogzip/\_source\_io.py           |       82 |        2 |       22 |        3 |     95.19% |31-\>33, 138, 145 |
| src/aiogzip/\_streaming.py            |      129 |        0 |       44 |        2 |     98.84% |239-\>242, 259-\>exit |
| src/aiogzip/\_text.py                 |     1220 |       40 |      494 |       36 |     94.98% |581, 583, 613, 725, 832-\>exit, 836-838, 843, 855-857, 877-879, 890-\>exit, 916-\>exit, 923, 967, 974, 1116-\>exit, 1173, 1208-\>1211, 1233, 1258, 1264-\>1267, 1270, 1313, 1360-1364, 1366, 1380, 1431, 1531-1532, 1612, 1699-1700, 1712, 1932, 2382, 2408-\>2410, 2414-\>2416, 2417, 2461-\>exit, 2466-2468, 2511-\>exit, 2533-\>2536, 2537-\>exit |
| src/aiogzip/codec.py                  |      551 |        6 |      174 |        7 |     98.21% |80, 86-\>exit, 187, 206, 242-\>exit, 246-\>exit, 678, 711, 1034 |
| **TOTAL**                             | **5520** |  **252** | **2054** |  **172** | **94.03%** |           |


## Setup coverage badge

Below are examples of the badges you can use in your main branch `README` file.

### Direct image

[![Coverage badge](https://raw.githubusercontent.com/geoff-davis/aiogzip/python-coverage-comment-action-data/badge.svg)](https://htmlpreview.github.io/?https://github.com/geoff-davis/aiogzip/blob/python-coverage-comment-action-data/htmlcov/index.html)

This is the one to use if your repository is private or if you don't want to customize anything.

### [Shields.io](https://shields.io) Json Endpoint

[![Coverage badge](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/geoff-davis/aiogzip/python-coverage-comment-action-data/endpoint.json)](https://htmlpreview.github.io/?https://github.com/geoff-davis/aiogzip/blob/python-coverage-comment-action-data/htmlcov/index.html)

Using this one will allow you to [customize](https://shields.io/endpoint) the look of your badge.
It won't work with private repositories. It won't be refreshed more than once per five minutes.

### [Shields.io](https://shields.io) Dynamic Badge

[![Coverage badge](https://img.shields.io/badge/dynamic/json?color=brightgreen&label=coverage&query=%24.message&url=https%3A%2F%2Fraw.githubusercontent.com%2Fgeoff-davis%2Faiogzip%2Fpython-coverage-comment-action-data%2Fendpoint.json)](https://htmlpreview.github.io/?https://github.com/geoff-davis/aiogzip/blob/python-coverage-comment-action-data/htmlcov/index.html)

This one will always be the same color. It won't work for private repos. I'm not even sure why we included it.

## What is that?

This branch is part of the
[python-coverage-comment-action](https://github.com/marketplace/actions/python-coverage-comment)
GitHub Action. All the files in this branch are automatically generated and may be
overwritten at any moment.