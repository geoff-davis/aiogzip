# Repository Coverage

[Full report](https://htmlpreview.github.io/?https://github.com/geoff-davis/aiogzip/blob/python-coverage-comment-action-data/htmlcov/index.html)

| Name                                  |    Stmts |     Miss |   Branch |   BrPart |      Cover |   Missing |
|-------------------------------------- | -------: | -------: | -------: | -------: | ---------: | --------: |
| examples/concurrent\_jsonl\_ingest.py |      355 |       39 |       90 |       17 |     86.52% |49-\>exit, 170, 220, 229, 250-\>245, 284-\>288, 287, 290, 311, 317, 384, 386, 422-\>exit, 452-453, 463-464, 481-493, 569, 572-\>580, 584-595, 599-605, 616-623 |
| examples/fragmented\_transport.py     |      326 |       69 |       62 |       10 |     78.09% |43-\>exit, 45-\>exit, 49-\>exit, 84, 99-101, 107, 134, 194, 201, 256, 260-261, 293-295, 315, 340, 369-373, 408-458, 462-470, 474-479, 487-489 |
| src/aiogzip/\_\_init\_\_.py           |       63 |        0 |       22 |        6 |     92.94% |134-\>exit, 156-\>exit, 175-\>exit, 236-\>exit, 258-\>exit, 277-\>exit |
| src/aiogzip/\_\_main\_\_.py           |       86 |        4 |       22 |        2 |     94.44% |34, 117, 120-121 |
| src/aiogzip/\_binary.py               |     1365 |       57 |      578 |       53 |     94.13% |160, 174, 586, 665, 667-\>694, 749, 808, 817-\>819, 827, 830, 834-\>836, 837, 964, 973, 1018, 1107-1111, 1129, 1176, 1178, 1180, 1193-1198, 1203-\>1205, 1268, 1308, 1382, 1542, 1547, 1561, 1773-\>exit, 1815-\>1818, 1825, 1827-\>exit, 1888-\>1891, 1891-\>exit, 1964, 1985-\>1987, 2002, 2007, 2038-\>2050, 2066-\>exit, 2099-\>2101, 2114, 2142-\>2148, 2180-\>2182, 2198, 2207-2209, 2250, 2258-\>exit, 2282, 2294-2301, 2354, 2360-\>2362, 2402-2407, 2423-\>2426, 2437-2440, 2478, 2503-\>exit |
| src/aiogzip/\_codec\_async.py         |      144 |        1 |       34 |        0 |     99.44% |       243 |
| src/aiogzip/\_codec\_buffer.py        |      231 |        6 |       90 |        8 |     95.64% |28, 73-\>exit, 116, 118, 133, 137, 216, 297-\>exit |
| src/aiogzip/\_common.py               |      231 |        7 |      126 |        9 |     95.52% |167, 170, 182-184, 193-195, 322, 419-\>exit, 426-\>exit, 433-\>exit, 434-\>exit, 435-\>exit, 448-\>exit |
| src/aiogzip/\_engine.py               |      126 |       17 |       64 |       13 |     82.11% |48, 93, 97, 104, 111-113, 116, 119-121, 168, 187, 199, 215, 228, 284 |
| src/aiogzip/\_gzip\_header.py         |      215 |        1 |       90 |        1 |     99.34% |        77 |
| src/aiogzip/\_inspection.py           |      105 |        2 |       28 |        3 |     96.24% |148, 164, 177-\>179 |
| src/aiogzip/\_iterable\_reader.py     |      121 |        0 |       54 |        1 |     99.43% | 226-\>228 |
| src/aiogzip/\_metadata.py             |       10 |        0 |        0 |        0 |    100.00% |           |
| src/aiogzip/\_oneshot.py              |       37 |        0 |       10 |        0 |    100.00% |           |
| src/aiogzip/\_opening.py              |       97 |        2 |       38 |        2 |     97.04% |  128, 130 |
| src/aiogzip/\_source\_io.py           |       82 |        2 |       22 |        3 |     95.19% |31-\>33, 138, 145 |
| src/aiogzip/\_streaming.py            |      129 |        0 |       44 |        2 |     98.84% |239-\>242, 259-\>exit |
| src/aiogzip/\_text.py                 |     1220 |       40 |      494 |       36 |     94.98% |582, 584, 614, 726, 833-\>exit, 837-839, 844, 856-858, 878-880, 891-\>exit, 917-\>exit, 924, 968, 975, 1117-\>exit, 1174, 1209-\>1212, 1234, 1259, 1265-\>1268, 1271, 1314, 1361-1365, 1367, 1381, 1432, 1532-1533, 1613, 1700-1701, 1713, 1933, 2383, 2409-\>2411, 2415-\>2417, 2418, 2462-\>exit, 2467-2469, 2512-\>exit, 2534-\>2537, 2538-\>exit |
| src/aiogzip/codec.py                  |      547 |        6 |      174 |        7 |     98.20% |80, 86-\>exit, 187, 206, 236-\>exit, 240-\>exit, 634, 667, 990 |
| **TOTAL**                             | **5490** |  **253** | **2042** |  **173** | **93.97%** |           |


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