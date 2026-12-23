# Repository Coverage

[Full report](https://htmlpreview.github.io/?https://github.com/geoff-davis/aiogzip/blob/python-coverage-comment-action-data/htmlcov/index.html)

| Name                                  |    Stmts |     Miss |   Branch |   BrPart |      Cover |   Missing |
|-------------------------------------- | -------: | -------: | -------: | -------: | ---------: | --------: |
| examples/concurrent\_jsonl\_ingest.py |      355 |       39 |       90 |       16 |     86.74% |49-\>exit, 170, 220, 229, 250-\>245, 287, 290, 311, 317, 384, 386, 422-\>exit, 452-453, 463-464, 481-493, 569, 572-\>580, 584-595, 599-605, 616-623 |
| examples/fragmented\_transport.py     |      326 |       69 |       62 |       10 |     78.09% |43-\>exit, 45-\>exit, 49-\>exit, 84, 99-101, 107, 134, 194, 201, 256, 260-261, 293-295, 315, 340, 369-373, 408-458, 462-470, 474-479, 487-489 |
| src/aiogzip/\_\_init\_\_.py           |       63 |        0 |       22 |        6 |     92.94% |134-\>exit, 156-\>exit, 175-\>exit, 236-\>exit, 258-\>exit, 277-\>exit |
| src/aiogzip/\_\_main\_\_.py           |       86 |        4 |       22 |        2 |     94.44% |34, 117, 120-121 |
| src/aiogzip/\_binary.py               |     1401 |       56 |      592 |       52 |     94.38% |165, 179, 595, 688, 690-\>717, 772, 840, 849-\>851, 859, 862, 866-\>868, 869, 996, 1005, 1050, 1139-1143, 1297, 1299, 1301, 1314-1319, 1324-\>1326, 1389, 1429, 1503, 1663, 1668, 1682, 1894-\>exit, 1936-\>1939, 1946, 1948-\>exit, 2009-\>2012, 2012-\>exit, 2085, 2106-\>2108, 2123, 2128, 2159-\>2171, 2187-\>exit, 2220-\>2222, 2235, 2263-\>2269, 2301-\>2303, 2319, 2328-2330, 2371, 2379-\>exit, 2403, 2415-2422, 2480, 2486-\>2488, 2528-2533, 2549-\>2552, 2563-2566, 2604, 2629-\>exit |
| src/aiogzip/\_codec\_async.py         |      144 |        1 |       34 |        0 |     99.44% |       243 |
| src/aiogzip/\_codec\_buffer.py        |      231 |        6 |       90 |        8 |     95.64% |28, 73-\>exit, 116, 118, 133, 137, 216, 297-\>exit |
| src/aiogzip/\_common.py               |      242 |        7 |      128 |        9 |     95.68% |200, 203, 215-217, 226-228, 355, 452-\>exit, 459-\>exit, 466-\>exit, 467-\>exit, 468-\>exit, 481-\>exit |
| src/aiogzip/\_engine.py               |      126 |       17 |       64 |       13 |     82.11% |48, 93, 97, 104, 111-113, 116, 119-121, 168, 187, 199, 215, 228, 284 |
| src/aiogzip/\_gzip\_header.py         |      215 |        1 |       90 |        1 |     99.34% |        77 |
| src/aiogzip/\_inspection.py           |      105 |        2 |       28 |        3 |     96.24% |148, 164, 177-\>179 |
| src/aiogzip/\_iterable\_reader.py     |      122 |        0 |       54 |        1 |     99.43% | 229-\>231 |
| src/aiogzip/\_metadata.py             |       10 |        0 |        0 |        0 |    100.00% |           |
| src/aiogzip/\_oneshot.py              |       37 |        0 |       10 |        0 |    100.00% |           |
| src/aiogzip/\_opening.py              |       97 |        2 |       38 |        2 |     97.04% |  128, 130 |
| src/aiogzip/\_source\_io.py           |       82 |        2 |       22 |        3 |     95.19% |31-\>33, 138, 145 |
| src/aiogzip/\_streaming.py            |      129 |        0 |       44 |        2 |     98.84% |240-\>243, 260-\>exit |
| src/aiogzip/\_text.py                 |     1231 |       40 |      496 |       36 |     95.02% |585, 587, 631, 743, 850-\>exit, 854-856, 861, 873-875, 895-897, 917-\>exit, 943-\>exit, 950, 994, 1001, 1143-\>exit, 1200, 1235-\>1238, 1260, 1285, 1291-\>1294, 1297, 1340, 1387-1391, 1393, 1407, 1458, 1558-1559, 1639, 1726-1727, 1739, 1959, 2409, 2435-\>2437, 2441-\>2443, 2444, 2488-\>exit, 2493-2495, 2538-\>exit, 2565-\>2568, 2569-\>exit |
| src/aiogzip/codec.py                  |      551 |        6 |      174 |        7 |     98.21% |80, 86-\>exit, 187, 206, 242-\>exit, 246-\>exit, 678, 711, 1034 |
| **TOTAL**                             | **5553** |  **252** | **2060** |  **171** | **94.08%** |           |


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