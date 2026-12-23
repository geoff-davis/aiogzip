# Repository Coverage

[Full report](https://htmlpreview.github.io/?https://github.com/geoff-davis/aiogzip/blob/python-coverage-comment-action-data/htmlcov/index.html)

| Name                                  |    Stmts |     Miss |   Branch |   BrPart |      Cover |   Missing |
|-------------------------------------- | -------: | -------: | -------: | -------: | ---------: | --------: |
| examples/concurrent\_jsonl\_ingest.py |      355 |       39 |       90 |       17 |     86.52% |49-\>exit, 170, 220, 229, 250-\>245, 284-\>288, 287, 290, 311, 317, 384, 386, 422-\>exit, 452-453, 463-464, 481-493, 569, 572-\>580, 584-595, 599-605, 616-623 |
| examples/fragmented\_transport.py     |      326 |       69 |       62 |       10 |     78.09% |43-\>exit, 45-\>exit, 49-\>exit, 84, 99-101, 107, 134, 194, 201, 256, 260-261, 293-295, 315, 340, 369-373, 408-458, 462-470, 474-479, 487-489 |
| src/aiogzip/\_\_init\_\_.py           |       63 |        0 |       22 |        6 |     92.94% |134-\>exit, 156-\>exit, 175-\>exit, 236-\>exit, 258-\>exit, 277-\>exit |
| src/aiogzip/\_\_main\_\_.py           |       99 |        4 |       24 |        2 |     95.12% |57, 166, 169-170 |
| src/aiogzip/\_binary.py               |     1425 |       56 |      600 |       51 |     94.52% |168, 182, 607, 733, 735-\>762, 817, 885, 894-\>896, 904, 907, 911-\>913, 914, 1041, 1050, 1095, 1184-1188, 1352, 1354, 1356, 1369-1374, 1379-\>1381, 1444, 1484, 1558, 1718, 1723, 1737, 1953-\>exit, 1995-\>1998, 2005, 2007-\>exit, 2068-\>2071, 2071-\>exit, 2144, 2165-\>2167, 2182, 2187, 2218-\>2230, 2246-\>exit, 2279-\>2281, 2294, 2322-\>2328, 2360-\>2362, 2378, 2387-2389, 2431, 2463, 2475-2482, 2540, 2546-\>2548, 2588-2593, 2609-\>2612, 2623-2626, 2664, 2689-\>exit |
| src/aiogzip/\_codec\_async.py         |      144 |        1 |       34 |        0 |     99.44% |       243 |
| src/aiogzip/\_codec\_buffer.py        |      231 |        6 |       90 |        8 |     95.64% |28, 73-\>exit, 116, 118, 133, 137, 216, 297-\>exit |
| src/aiogzip/\_common.py               |      245 |        7 |      128 |        9 |     95.71% |206, 209, 221-223, 232-234, 361, 458-\>exit, 465-\>exit, 472-\>exit, 473-\>exit, 474-\>exit, 487-\>exit |
| src/aiogzip/\_engine.py               |      126 |       17 |       64 |       13 |     82.11% |48, 93, 97, 104, 111-113, 116, 119-121, 168, 187, 199, 215, 228, 284 |
| src/aiogzip/\_gzip\_header.py         |      215 |        1 |       90 |        1 |     99.34% |        77 |
| src/aiogzip/\_inspection.py           |      105 |        2 |       28 |        3 |     96.24% |148, 164, 177-\>179 |
| src/aiogzip/\_iterable\_reader.py     |      122 |        0 |       54 |        1 |     99.43% | 229-\>231 |
| src/aiogzip/\_metadata.py             |       10 |        0 |        0 |        0 |    100.00% |           |
| src/aiogzip/\_oneshot.py              |       37 |        0 |       10 |        0 |    100.00% |           |
| src/aiogzip/\_opening.py              |       97 |        2 |       38 |        2 |     97.04% |  128, 130 |
| src/aiogzip/\_source\_io.py           |       82 |        2 |       22 |        3 |     95.19% |31-\>33, 138, 145 |
| src/aiogzip/\_streaming.py            |      129 |        0 |       44 |        2 |     98.84% |240-\>243, 260-\>exit |
| src/aiogzip/\_text.py                 |     1231 |       40 |      496 |       35 |     95.08% |586, 588, 633, 745, 852-\>exit, 856-858, 863, 875-877, 897-899, 919-\>exit, 945-\>exit, 952, 996, 1003, 1145-\>exit, 1202, 1237-\>1240, 1262, 1287, 1293-\>1296, 1299, 1342, 1389-1393, 1395, 1409, 1460, 1560-1561, 1641, 1728-1729, 1741, 1961, 2412, 2438-\>2440, 2444-\>2446, 2447, 2497-2499, 2542-\>exit, 2569-\>2572, 2573-\>exit |
| src/aiogzip/codec.py                  |      551 |        6 |      174 |        7 |     98.21% |80, 86-\>exit, 187, 206, 242-\>exit, 246-\>exit, 678, 711, 1034 |
| **TOTAL**                             | **5593** |  **252** | **2070** |  **170** | **94.13%** |           |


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