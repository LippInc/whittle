import sys, openpyxl
wb = openpyxl.load_workbook(sys.argv[1])
print('sheets:', wb.sheetnames)
