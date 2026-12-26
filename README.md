# Repository Coverage

[Full report](https://htmlpreview.github.io/?https://github.com/geoff-davis/aiogzip/blob/python-coverage-comment-action-data/htmlcov/index.html)

| Name                                  |    Stmts |     Miss |   Branch |   BrPart |      Cover |   Missing |
|-------------------------------------- | -------: | -------: | -------: | -------: | ---------: | --------: |
| examples/concurrent\_jsonl\_ingest.py |      355 |       39 |       90 |       17 |     86.52% |49-\>exit, 170, 220, 229, 250-\>245, 284-\>288, 287, 290, 311, 317, 384, 386, 422-\>exit, 452-453, 463-464, 481-493, 569, 572-\>580, 584-595, 599-605, 616-623 |
| examples/fragmented\_transport.py     |      326 |       69 |       62 |       10 |     78.09% |43-\>exit, 45-\>exit, 49-\>exit, 84, 99-101, 107, 134, 194, 201, 256, 260-261, 293-295, 315, 340, 369-373, 408-458, 462-470, 474-479, 487-489 |
| src/aiogzip/\_\_init\_\_.py           |       63 |        0 |       22 |        6 |     92.94% |134-\>exit, 156-\>exit, 175-\>exit, 236-\>exit, 258-\>exit, 277-\>exit |
| src/aiogzip/\_\_main\_\_.py           |       99 |        4 |       24 |        2 |     95.12% |57, 166, 169-170 |
| src/aiogzip/\_binary.py               |     1433 |       50 |      596 |       49 |     94.92% |172, 186, 736, 738-\>765, 820, 888, 897-\>899, 907, 910, 914-\>916, 917, 1044, 1053, 1098, 1355, 1357, 1359, 1372-1377, 1382-\>1384, 1447, 1487, 1561, 1721, 1726, 1740, 1944-\>exit, 1986-\>1989, 1996, 1998-\>exit, 2059-\>2062, 2062-\>exit, 2135, 2156-\>2161, 2176, 2181, 2214-\>2226, 2263-\>exit, 2296-\>2298, 2311, 2339-\>2345, 2377-\>2379, 2395, 2404-2406, 2448, 2480, 2492-2499, 2557, 2563-\>2565, 2605-2610, 2626-\>2629, 2640-2643, 2681, 2706-\>exit |
| src/aiogzip/\_codec\_async.py         |      146 |        1 |       34 |        0 |     99.44% |       252 |
| src/aiogzip/\_codec\_buffer.py        |      231 |        6 |       90 |        8 |     95.64% |28, 73-\>exit, 116, 118, 133, 137, 216, 297-\>exit |
| src/aiogzip/\_common.py               |      245 |        7 |      128 |        9 |     95.71% |206, 209, 221-223, 232-234, 361, 458-\>exit, 465-\>exit, 472-\>exit, 473-\>exit, 474-\>exit, 487-\>exit |
| src/aiogzip/\_engine.py               |      126 |       17 |       64 |       13 |     82.11% |48, 93, 97, 104, 111-113, 116, 119-121, 168, 187, 199, 215, 228, 284 |
| src/aiogzip/\_gzip\_header.py         |      215 |        1 |       90 |        1 |     99.34% |        77 |
| src/aiogzip/\_inspection.py           |      105 |        2 |       28 |        3 |     96.24% |148, 164, 177-\>179 |
| src/aiogzip/\_iterable\_reader.py     |      122 |        0 |       54 |        1 |     99.43% | 229-\>231 |
| src/aiogzip/\_metadata.py             |       10 |        0 |        0 |        0 |    100.00% |           |
| src/aiogzip/\_oneshot.py              |       37 |        0 |       10 |        0 |    100.00% |           |
| src/aiogzip/\_opening.py              |       93 |        0 |       34 |        0 |    100.00% |           |
| src/aiogzip/\_source\_io.py           |       82 |        2 |       22 |        3 |     95.19% |31-\>33, 138, 145 |
| src/aiogzip/\_streaming.py            |      129 |        0 |       44 |        2 |     98.84% |240-\>243, 260-\>exit |
| src/aiogzip/\_text.py                 |     1219 |       35 |      488 |       32 |     95.61% |625, 737, 844-\>exit, 848-850, 855, 867-869, 889-891, 911-\>exit, 937-\>exit, 944, 988, 995, 1137-\>exit, 1194, 1229-\>1232, 1254, 1279, 1285-\>1288, 1291, 1334, 1380, 1394, 1445, 1545-1546, 1626, 1706-1707, 1719, 1939, 2385, 2411-\>2413, 2417-\>2419, 2420, 2470-2472, 2515-\>exit, 2542-\>2545, 2546-\>exit |
| src/aiogzip/codec.py                  |      551 |        6 |      174 |        7 |     98.21% |80, 86-\>exit, 187, 206, 242-\>exit, 246-\>exit, 678, 711, 1034 |
| **TOTAL**                             | **5587** |  **239** | **2054** |  **163** | **94.40%** |           |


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