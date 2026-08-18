"""
One-off data fix: set EmployeeBasicInformation.employee_salary_location from the
site list supplied in /home/sakib2186/Downloads/1.xlsx (2026-08-18).

The spreadsheet rows are frozen into ROWS below so this command needs no Excel
file and no openpyxl on the server. Employee IDs in the sheet are bare numbers
("10006"); the database primary keys carry a "TCL" prefix ("TCL10006"), which
EMPLOYEE_ID_PREFIX applies.

Locations are re-resolved by name at runtime and each name must match exactly
one CompanyLocation, so the command aborts rather than writing a wrong FK if the
target database's location table differs from the one this was verified against.

Usage:
    python manage.py update_salary_locations              # dry run, writes nothing
    python manage.py update_salary_locations --apply      # writes, inside one transaction
"""

import csv
import os
from datetime import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from business_company.models import CompanyLocation
from employee.models import EmployeeBasicInformation

EMPLOYEE_ID_PREFIX = 'TCL'

# Excel site short form -> CompanyLocation.name in the database
LOCATION_MAPPING = {
    'HO': 'Head Office',
    'HO-Jr': 'Head Office',
    'RCC': 'Rajshahi City Corporation (RCC) Project',
    'DNCC': 'Dhaka North City Corporation (DNCC) Project',
    'Gazipur': 'PMP Gazipur',
    'Senaneer-2': 'Shenaneer - 2 Project',
    'Jolshiri': 'Jalshiri Bridge Project',
    'Ashulia': 'Ashulia Plant',
    'Shadhinata': 'Shadhinata Tower - 2 Project',
    'AWT': 'AWT Tower Project',
    'Padma': 'PMP Padma College',
    'Pangaon': 'Pangaon Periodic Maintenance Program (PMP) Project',
    'Narandia': 'Narandia Asphalt Plant',
    'Pabna': 'Pabna Bridge Project',
    'Jashore': 'Jashore Airport Runway Project',
    'T-3': 'HSIA Terminal 3',
    'Motijheel': "Motijheel Children's Park",
}

# CompanyLocation ids observed when this was verified against the copied
# production data. Used only as a guard: a mismatch aborts the run.
EXPECTED_LOCATION_IDS = {
    'Head Office': 1,
    'AWT Tower Project': 2,
    'Ashulia Plant': 3,
    'Dhaka North City Corporation (DNCC) Project': 4,
    'Jashore Airport Runway Project': 7,
    'Jalshiri Bridge Project': 8,
    'Narandia Asphalt Plant': 10,
    'Pabna Bridge Project': 11,
    'Rajshahi City Corporation (RCC) Project': 12,
    'Shadhinata Tower - 2 Project': 13,
    'Shenaneer - 2 Project': 14,
    'HSIA Terminal 3': 15,
    "Motijheel Children's Park": 17,
    'PMP Padma College': 18,
    'PMP Gazipur': 19,
    'Pangaon Periodic Maintenance Program (PMP) Project': 20,
}

# (employee id without prefix, name as written in the sheet, site short form).
# Rows without an employee id were dropped when this list was generated.
ROWS = [
    ('10006', 'Lt Col S.M. Shahjalal (Retd)', 'HO'),
    ('10002', 'Md. Masudur Rahman', 'HO'),
    ('10005', 'Tutan Kumar Roy', 'HO'),
    ('10077', 'Lt. Col. Md. Zakir Hossain (Retd.)', 'HO'),
    ('10094', 'Lt. Col. Md. Khijir Khan (Retd.)', 'HO'),
    ('10078', 'Col. S M Morshed Sorower (Retd.)', 'HO'),
    ('10123', 'Mohammad Unus Ali', 'HO'),
    ('10007', 'Mosabbir Ahamed', 'HO'),
    ('10008', 'Major Mahtab-E-Razu (Retd.)', 'HO'),
    ('10009', 'Md. Imran Islam', 'HO'),
    ('10109', 'Shahidul Islam', 'HO'),
    ('11001', 'Md. Anisul Haque', 'HO'),
    ('10113', 'Md. Mahadee Hasan Shourav', 'HO'),
    ('10102', 'Md. Firoz Alam', 'HO'),
    ('10135', 'S.M. Towfiq Islam', 'HO'),
    ('10091', 'Md. Shahrior Zaman', 'HO'),
    ('10100', 'Miftah Fardin Rahman', 'HO'),
    ('10127', 'Mohammad Mahbub Alam', 'HO'),
    ('10073', 'Md. Noornobe Akondo', 'HO'),
    ('10079', 'Dewan Raisul Hakim', 'HO'),
    ('10134', 'Md Mahedi Hasan', 'HO'),
    ('10036', 'Md. Shohel Miah', 'HO'),
    ('10076', 'Md. Imran Hossain', 'HO'),
    ('10098', 'Md. Shayok Mollah', 'HO'),
    ('10035', 'Budrunnesa Riya', 'HO'),
    ('10014', 'Md. Iftekhairul Islam', 'HO'),
    ('10114', 'Md. Jahid Hasan', 'HO'),
    ('10074', 'Shah Istiaque Julhas', 'HO'),
    ('10013', 'Saidur Rahman', 'HO'),
    ('10072', 'Kazi Abu Hanif', 'HO'),
    ('10011', 'Md. Mohin Uddin', 'HO'),
    ('10124', 'Md. Mamun', 'HO'),
    ('6012', 'Mehedi Hasan', 'HO'),
    ('10096', 'Aninda Roy', 'HO'),
    ('10095', 'Farhan Ishrak Tahmid', 'HO'),
    ('10032', 'Masum Billah', 'HO'),
    ('10033', 'Md. A Mahit Laskar', 'HO'),
    ('10105', 'Md. Sakib Sami', 'HO'),
    ('10125', 'Ahsanul Amin Shanto', 'HO'),
    ('10126', 'Syed Saurav Anwar Niloy', 'HO'),
    ('10132', 'Md. Ashraful Alam', 'HO'),
    ('10140', 'Mufti Enayet Ullah', 'HO-Jr'),
    ('10141', 'Hafez Md. Jahangir', 'HO-Jr'),
    ('10093', 'Mehedi Hasan Mozumder', 'HO-Jr'),
    ('10103', 'Md. Kamrul Islam', 'HO-Jr'),
    ('10117', 'Md. Eklas Shek', 'HO-Jr'),
    ('10137', 'Md. Jahangir', 'HO-Jr'),
    ('10087', 'Md. Shahin Alam', 'HO-Jr'),
    ('10084', 'Md. Mehedee Hasan Reza', 'HO-Jr'),
    ('10138', 'Md. Robel', 'HO-Jr'),
    ('10136', 'Md. Sohel Rana', 'HO-Jr'),
    ('10115', 'Md. Ujjwal Shaikh', 'HO-Jr'),
    ('10116', 'Pappa Kumar Nandi', 'HO-Jr'),
    ('10051', 'Md. Al Amin Mondol', 'HO-Jr'),
    ('10054', 'Md. Shourov Rahman', 'HO-Jr'),
    ('10052', 'Md. Al-Amin Hossain', 'HO-Jr'),
    ('10055', 'Md. Abu Bakkar Siddik', 'HO-Jr'),
    ('10120', 'Md. Rabbi Hasan', 'HO-Jr'),
    ('10131', 'Md. Nahid', 'HO-Jr'),
    ('10139', 'Md. Raju Ahmed', 'HO-Jr'),
    ('4015', 'Md. Rohan Mridha', 'RCC'),
    ('4058', 'Md. Rakib Uddin', 'RCC'),
    ('40073', 'Md. Kafi Rahman', 'RCC'),
    ('40074', 'Washiqur Rahman', 'RCC'),
    ('40075', 'Wasibi Khoda', 'RCC'),
    ('40076', 'Al-Amin', 'RCC'),
    ('4023', 'Topan Shikder', 'RCC'),
    ('8002', 'Md. Abdur Rahim Khan', 'DNCC'),
    ('8017', 'Md. Sohanur Rahman Sakil', 'DNCC'),
    ('8013', 'B.M. Mohibul Hossain', 'DNCC'),
    ('8003', 'Md. Showkat Emran', 'DNCC'),
    ('8004', 'Md. Mehedi Hasan Bayezid', 'DNCC'),
    ('8016', 'Md. Uzzal Hossain', 'DNCC'),
    ('8007', 'Gafur', 'DNCC'),
    ('80021', 'Md. Ansar Ali', 'DNCC'),
    ('70022', 'Md. Jakir Hossain', 'DNCC'),
    ('70034', 'Md. Ridoy Hossain', 'DNCC'),
    ('60053', 'Md. Palash Rana', 'Gazipur'),
    ('18009', 'Md. Shahin Khan', 'DNCC'),
    ('14012', 'Golam Mortuza', 'DNCC'),
    ('60105', 'Md. Salim Mia', 'DNCC'),
    ('12025', 'Md. Sumon Mandol', 'DNCC'),
    ('12023', 'Md. Yasin Arafat', 'DNCC'),
    ('22009', 'Joarder Jahangir Hossain', 'Senaneer-2'),
    ('22006', 'Faruk Shekh', 'Senaneer-2'),
    ('22015', 'Md. Amran Bashar', 'Senaneer-2'),
    ('22013', 'Md. Aktaruzzaman Raju', 'Senaneer-2'),
    ('22005', 'Md. Ariful Islam', 'Senaneer-2'),
    ('22008', 'Md. Shourov Mia', 'Senaneer-2'),
    ('22011', 'Md. Alif Nur', 'Senaneer-2'),
    ('4209', 'Gufran Molla', 'Senaneer-2'),
    ('4052', 'Md. Sultan Mahmud', 'Senaneer-2'),
    ('4030', 'Abu Bakar', 'Senaneer-2'),
    ('22010', 'Md. Anwar Hossen Molla', 'Senaneer-2'),
    ('22012', 'Afsar Uddin Bakaul', 'Senaneer-2'),
    ('22016', 'Md. Osman Goni', ''),
    ('22017', 'Md. Leyakath', ''),
    ('22018', 'Md. Anar Ali', ''),
    ('22019', 'Md. Asadul Islam', ''),
    ('21001', 'Md. Usuf Ali', 'Jolshiri'),
    ('21003', 'Monzur Morshed', 'Jolshiri'),
    ('21002', 'Monir Ahmed', 'Jolshiri'),
    ('17008', 'Dewan Sajidul Islam', 'Jolshiri'),
    ('21006', 'Asaduzzaman', 'Jolshiri'),
    ('21007', 'Nayem Mia', 'Jolshiri'),
    ('21008', 'Md. Mizanur Rahman', 'Jolshiri'),
    ('60067', 'Rafiqul Islam', 'Jolshiri'),
    ('12014', 'Sohel', 'Jolshiri'),
    ('70001', 'Md. Shakil Khan', 'Ashulia'),
    ('70002', 'Mizanur Rahman', 'Ashulia'),
    ('70003', 'Ahadud Jaman', 'Ashulia'),
    ('18005', 'Md. Ruhul Amin', 'Ashulia'),
    ('4071', 'Khokon Mizi', 'Ashulia'),
    ('12026', 'Sushangko Pal', 'Ashulia'),
    ('12027', 'Md. Mobarak Mize', 'Ashulia'),
    ('12029', 'Chanchal Shil', 'Ashulia'),
    ('70057', 'Md. Arifur Rahaman', 'Ashulia'),
    ('14010', 'Md. Alauddin', 'Ashulia'),
    ('14006', 'Md. Hasan Habib', 'Ashulia'),
    ('14011', 'Md. Mostofa Sheikh', 'Ashulia'),
    ('12015', 'Md. Abdul Alim', 'Ashulia'),
    ('70063', 'Mursalin Molla', 'Ashulia'),
    ('70067', 'Md. Ainal Hossain', 'Ashulia'),
    ('70058', 'Md. Abu Sahyed', 'Ashulia'),
    ('16034', 'Md. Azgar Hossain', 'Shadhinata'),
    ('16031', 'Md. Nooruzzaman Hossen', 'Shadhinata'),
    ('17002', 'Nazmul Alam Sarkar', 'Shadhinata'),
    ('16029', 'Mahmud Hasan', 'Shadhinata'),
    ('16007', 'Billal Biswas', 'Shadhinata'),
    ('16019', 'Abu Sayed', 'Shadhinata'),
    ('16021', 'Shohag Uddin', 'Shadhinata'),
    ('16005', 'Mujibur Rahman', 'Shadhinata'),
    ('16011', 'Abrar Hossain', 'Shadhinata'),
    ('70060', 'Abu Hena Mohammad Nasim', 'Shadhinata'),
    ('70061', 'Moinul Islam Mahin', 'Shadhinata'),
    ('70059', 'Md. Raja Mia', 'Shadhinata'),
    ('70050', 'Md. Masud Rana', 'Shadhinata'),
    ('70038', 'Shariful Islam', 'Shadhinata'),
    ('70042', 'Md. Sohag', 'Shadhinata'),
    ('70043', 'Md. Moynul Islam', 'Shadhinata'),
    ('70056', 'Md Masud Rana', 'Shadhinata'),
    ('70045', 'Jahid', 'Shadhinata'),
    ('70048', 'Md Dipu Mandal', 'Shadhinata'),
    ('17014', 'Md. Nurul Islam', 'Shadhinata'),
    ('70030', 'Md. Shakib Shekh', 'Shadhinata'),
    ('70021', 'Seikh Anamul', 'Shadhinata'),
    ('12010', 'Md. Asraful Alom', 'Shadhinata'),
    ('16001', 'Mahfuj Ahmed', 'AWT'),
    ('16006', 'Avi Munna Das', 'AWT'),
    ('17006', 'Kumad Karnakar', 'AWT'),
    ('17007', 'Shakh Md. Shohel', 'AWT'),
    ('16003', 'Md. Jakir Hossain', 'AWT'),
    ('17029', 'Md. Shahin Bhuiyan', 'AWT'),
    ('17017', 'Rakibul Hasan', 'AWT'),
    ('17020', 'Md. Shaiyan Hossan', 'AWT'),
    ('17005', 'Md. Mujibur Rahman', 'AWT'),
    ('17012', 'Sharif Miah', 'AWT'),
    ('16020', 'Emon Hossain', 'AWT'),
    ('16025', 'Md. Forhad Hossain', 'AWT'),
    ('16014', 'Mukul Khan', 'AWT'),
    ('16015', 'Shohel', 'AWT'),
    ('16022', 'Md. Sirazul Islam', 'AWT'),
    ('16018', 'Md. Ashek Mia', 'AWT'),
    ('17021', 'Md. Sumon Mia', 'AWT'),
    ('17022', 'Md. Lemon Islam', 'AWT'),
    ('16026', 'Md. Eyamin Hosen', 'AWT'),
    ('17026', 'Md. Amdadul Haque', 'AWT'),
    ('17015', 'Md. Liton Mia', 'AWT'),
    ('16028', 'Md. Roman Mia', 'AWT'),
    ('17024', 'Ozib Sheikh', 'AWT'),
    ('16033', 'Md. Likhon Mondol', 'AWT'),
    ('17010', 'Md Hridoy', 'AWT'),
    ('70041', 'Md. Azad Miah', 'AWT'),
    ('70062', 'Md. Shoriful Islam', 'AWT'),
    ('70027', 'Rahim Khan', 'AWT'),
    ('17030', 'Md Kawsar Mian', 'AWT'),
    ('17031', 'Md. Saeid Mia', 'AWT'),
    ('17033', 'Md. Robin', 'AWT'),
    ('70064', 'Tuhin Mia', 'AWT'),
    ('70065', 'Md. Kobir Hosin', 'AWT'),
    ('70066', 'Md Zakir Hossain', 'AWT'),
    ('12001', 'Md. Shahadat Hossain Khan', 'Padma'),
    ('14001', 'Md. Mizanur Rahman', 'Padma'),
    ('12004', 'Kamrujjaman', 'Padma'),
    ('14015', 'Md. Mosharof Hossen', 'Padma'),
    ('26001', 'Omid Hasan', 'Padma'),
    ('26002', 'Rahadul Islam', 'Padma'),
    ('12016', 'Md. Jahangir Alam', 'Padma'),
    ('18007', 'Md. Rofiqul Islam', 'Padma'),
    ('12030', 'Md. Rasedul Islam Rasel', 'Padma'),
    ('12003', 'Sweet Hossen', 'Pangaon'),
    ('12005', 'Md. Shahidul Islam', 'Pangaon'),
    ('12008', 'Md. Tariqul Islam', 'Pangaon'),
    ('12017', 'Md. Mostafizar Rahman', 'Pangaon'),
    ('70033', 'Md. Rajib Hossen', 'Pangaon'),
    ('40072', 'Md. Jahangir Alam', 'Pangaon'),
    ('14008', 'Md. Tanvir Rahman', 'Pangaon'),
    ('12007', 'Ragib Israg Shaki', 'Narandia'),
    ('12019', 'Abdul Mannan', 'Narandia'),
    ('18012', 'Md. Manik', 'Narandia'),
    ('18011', 'Abul Basher', 'Narandia'),
    ('25002', 'Md. Ahsan Habib', 'Motijheel'),
    ('25001', 'S.M. Tarik Hasan Sumon', 'Motijheel'),
    ('23001', 'Jahidul Akram Khan', 'Gazipur'),
    ('4003', 'Md. Ariful Islam', 'Gazipur'),
    ('4070', 'Mazibur Rahman', 'Gazipur'),
    ('23003', 'Md. Bajlur Rahman', 'Gazipur'),
    ('23002', 'Md. Rajib Mia', 'Gazipur'),
    ('12018', 'Shomon Mia', 'Gazipur'),
    ('19004', 'Md. Lutfar Rahman', 'Pabna'),
    ('19003', 'Mohammad Ali Haider', 'Pabna'),
    ('19005', 'Md. Golam Martuja', 'Pabna'),
    ('19006', 'Md. Ariful Islam', 'Pabna'),
    ('19007', 'Md. Shafikur Rahman', 'Pabna'),
    ('12009', 'Md. Salauddin', 'Pabna'),
    ('19009', 'Deba Sis Sarkar', 'Pabna'),
    ('19010', 'Md. Aslam Mondol', 'Pabna'),
    ('19011', 'Md. Jahurul Islam', 'Pabna'),
    ('19012', 'Muhammad Sakhawat Hossain', 'Pabna'),
    ('19013', 'Mst. Campa Khatun', 'Pabna'),
    ('60009', 'Shahadat Chowdhury', 'Jashore'),
    ('60010', 'Md. Al-Imran', 'Jashore'),
    ('60083', 'Md. Bodrul Haque', 'Jashore'),
    ('60014', 'Milon Kumar Hore', 'Jashore'),
    ('60013', 'Md. Nazrul Islam', 'Jashore'),
    ('60084', 'Shahin Ahmed Khan', 'Jashore'),
    ('4013', 'Nasiruddin Mollah', 'Jashore'),
    ('60016', 'Md. Liton Shaikh', 'Jashore'),
    ('60017', 'Mizanur Rahman', 'Jashore'),
    ('60018', 'Md. Parvez Hasan', 'Jashore'),
    ('60020', 'Md. Mamun Ar Rashid', 'Jashore'),
    ('60019', 'Al- Sakib', 'Jashore'),
    ('60035', 'Md. Alimul Bari Alif', 'Jashore'),
    ('17009', 'Mahmud Al Araf', 'Jashore'),
    ('14003', 'Md. Rasul Baksa', 'Gazipur'),
    ('60076', 'Md. Jahedul Islam', 'Jashore'),
    ('60111', 'Md. Wshim Akram Shuvo', 'Jashore'),
    ('60110', 'Rakibul Islam Rana', 'Jashore'),
    ('60140', 'Shamim Ferdous', 'Jashore'),
    ('60126', 'Ripon', 'Jashore'),
    ('60057', 'Md. Moznu Mia', 'Jashore'),
    ('60096', 'Md. Parvez', 'Jashore'),
    ('60058', 'Md. Hasmut Ali', 'Jashore'),
    ('60021', 'Md. Abdul Latif', 'Jashore'),
    ('10067', 'Mehedi Hasan', 'Jashore'),
    ('60138', 'Md. Abu Taher Howlader', 'Jashore'),
    ('60106', 'Masud Rana', 'Jashore'),
    ('60022', 'Amin Molla', 'Jashore'),
    ('60093', 'Md. Naimur Rahman', 'Jashore'),
    ('60107', 'Md. Asif Hasan', 'Jashore'),
    ('60108', 'Md. AL Mamun', 'Jashore'),
    ('60135', 'Md. Raju Islam', 'Jashore'),
    ('60132', 'Md. Hasib', 'Jashore'),
    ('60142', 'Md. Nazmul Hasan', 'Jashore'),
    ('4005', 'Mumnur Rasid', 'Jashore'),
    ('4008', 'Md. Faisal Islam', 'Jashore'),
    ('60023', 'Md. Shimul Anam', 'Jashore'),
    ('60147', 'Md. Atiqul Islam', 'Jashore'),
    ('60041', 'Md. Tariqul Islam Tareque', 'Jashore'),
    ('60081', 'Abdur Rahim', 'Jashore'),
    ('60155', 'Md. Ramjan', 'Jashore'),
    ('60079', 'Sumon Mollick', 'Jashore'),
    ('60034', 'Md. Safiqul Islam', 'Jashore'),
    ('60087', 'Md. Hazrat Ali', 'Jashore'),
    ('60089', 'Sarojit Biswas', 'Jashore'),
    ('60033', 'Md. Badon', 'Jashore'),
    ('60062', 'Kanchon', 'Jashore'),
    ('60144', 'Mohammad Rifat', 'Jashore'),
    ('60085', 'Md. Alfaz', 'Jashore'),
    ('14016', 'Md. Likhon Mia', 'Jashore'),
    ('60031', 'Azim Hossain', 'Jashore'),
    ('60103', 'Md. Mahthir Mohammed', 'Jashore'),
    ('60133', 'Rana Khan', 'Jashore'),
    ('60038', 'Md. Abul Hossain', 'Jashore'),
    ('60060', 'Harun', 'Jashore'),
    ('60044', 'Kazi Mahfuz Hassan', 'Jashore'),
    ('60123', 'Shaiful Islam', 'Jashore'),
    ('60124', 'Md. Elias Khan', 'Jashore'),
    ('60104', 'Nazrul Alam Khan', 'Gazipur'),
    ('60097', 'Prodip Chandra Pal', 'Gazipur'),
    ('60137', 'Entaz Ali', 'Jashore'),
    ('60082', 'Papel', 'Jashore'),
    ('60116', 'Fahim Khandaker Babu', 'Jashore'),
    ('60092', 'Taraq Jamal Khan', 'Jashore'),
    ('60118', 'Jahid Hasan', 'Jashore'),
    ('60139', 'Md. Mehedi Hasan', 'Jashore'),
    ('60130', 'Sajib Roy', 'Jashore'),
    ('60109', 'Md. Mohsin', 'Jashore'),
    ('60046', 'Md. Nozrul Isalm Mredha', 'Jashore'),
    ('60070', 'Md. Julfiqer Joy', 'Jashore'),
    ('60095', 'Jahangir Alam', 'Jashore'),
    ('60125', 'Md. Mijanur Rahman', 'Jashore'),
    ('60153', 'Md. Hasibul Hossain', 'Jashore'),
    ('60055', 'Md. Mokidul Islam', 'Jashore'),
    ('60056', 'Md. Munna Mulla', 'Jashore'),
    ('60090', 'Mohd. Monir', 'Jashore'),
    ('60121', 'Md. Kohinur Islam', 'Jashore'),
    ('60143', 'Md. Mamun Hossen', 'Jashore'),
    ('60091', 'Md. Hanif', 'Jashore'),
    ('60112', 'Md. Mosharaf Hosin', 'Jashore'),
    ('60136', 'Md Robiul Islam', 'Jashore'),
    ('60154', 'Md Juel Rana', 'Jashore'),
    ('4036', 'Md. Aminul Islam', 'Jashore'),
    ('60157', 'Shumon Ali', 'Jashore'),
    ('60115', 'Sabbir Hossain', 'Jashore'),
    ('60101', 'Md. Kamal Hossain', 'Jashore'),
    ('12022', 'Md. Rasal Mia', 'Jashore'),
    ('18010', 'Md. Arshad Ali', 'Jashore'),
    ('12020', 'Md. Imran Hossen Munna', 'Jashore'),
    ('60117', 'Rahat Khan Polas', 'Jashore'),
    ('60049', 'Delwar Hossain', 'Jashore'),
    ('60048', 'Md. Ohab', 'Jashore'),
    ('60068', 'Ahedul Islam', 'Jashore'),
    ('60069', 'Md. Halal Uddin', 'Jashore'),
    ('60122', 'Md. Ahadur Rahaman Shnto', 'Pangaon'),
    ('60134', 'Md Aminur Rahman', 'Jashore'),
    ('60151', 'Md. Abdur Rahim', 'Jashore'),
    ('60152', 'Md. Emon Hossen', 'Jashore'),
    ('60078', 'Md. Nahid Hasan', 'Jashore'),
    ('60102', 'Kazzol Hossen', 'Jashore'),
    ('60094', 'Md. Imran Sarker', 'Jashore'),
    ('60158', 'Md. Rasel Islam Sardar', 'Jashore'),
    ('60148', 'Arifur Rahman', 'Jashore'),
    ('60127', 'Md. Mukul Khandokar', 'Jashore'),
    ('60162', 'Omar Faruk Rabbi', 'Jashore'),
    ('60166', 'Mst Robya Begum', 'Jashore'),
    ('60072', 'Sarot Kumar Biswas', 'Jashore'),
    ('60165', 'Mst. Taslima Begum', 'Jashore'),
    ('60045', 'Md. Linkon Rahman', 'Jashore'),
    ('60037', 'Md. Shohag Hosen', 'Jashore'),
    ('60086', 'Md. Aminur Rahman', 'Jashore'),
    ('60039', 'Md. Faisal Hossain', 'Jashore'),
    ('60164', 'Khairul Alam', 'Jashore'),
    ('60163', 'Kamruzzaman', 'Jashore'),
    ('10081', 'Rezwan Kader Anik', 'HO'),
    ('10082', 'Imtiaz Zahan', 'HO'),
    ('10083', 'Md. Saddam Hossain', 'T-3'),
    ('13003', 'Arun Kumar Sarker', 'T-3'),
    ('13007', 'Moktaruzzaman Mollah', 'T-3'),
    ('13004', 'Md. Khodabox Pramanik', 'T-3'),
]


class Command(BaseCommand):
    help = "Set employee_salary_location from the frozen site list (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument(
            '--apply',
            action='store_true',
            help="Actually write the changes. Without this the command only reports.",
        )
        parser.add_argument(
            '--backup-dir',
            default='.',
            help="Directory for the pre-change backup CSV (default: current directory).",
        )

    def handle(self, *args, **options):
        apply_changes = options['apply']

        locations = self._resolve_locations()
        plan, unmapped = self._build_plan(locations)

        self._report(plan, unmapped)

        if not apply_changes:
            self.stdout.write(self.style.WARNING(
                "\nDRY RUN - nothing was written. Re-run with --apply to commit."
            ))
            return

        backup_path = self._write_backup(plan, options['backup_dir'])
        self.stdout.write("Backup written to %s" % backup_path)

        changed = [item for item in plan if item['changes']]
        with transaction.atomic():
            updated = 0
            by_location = {}
            for item in changed:
                by_location.setdefault(item['new_location'].id, []).append(item['pk'])

            for location_id, pks in by_location.items():
                updated += EmployeeBasicInformation.objects.filter(
                    pk__in=pks
                ).update(employee_salary_location_id=location_id)

            if updated != len(changed):
                raise CommandError(
                    "Expected to update %d rows but updated %d - rolling back."
                    % (len(changed), updated)
                )

            self._verify(plan)

        self.stdout.write(self.style.SUCCESS(
            "\nDone. %d employees updated, %d already correct." % (
                len(changed), len(plan) - len(changed)
            )
        ))

    def _resolve_locations(self):
        """Map each site short form to a CompanyLocation, aborting on any surprise."""
        resolved = {}
        errors = []
        for short_form, location_name in LOCATION_MAPPING.items():
            matches = list(CompanyLocation.objects.filter(name=location_name))
            if len(matches) != 1:
                errors.append(
                    "%r -> %r matched %d CompanyLocation rows (expected exactly 1)"
                    % (short_form, location_name, len(matches))
                )
                continue

            location = matches[0]
            expected_id = EXPECTED_LOCATION_IDS.get(location_name)
            if expected_id is not None and location.id != expected_id:
                errors.append(
                    "%r resolved to CompanyLocation id=%d but id=%d was expected"
                    % (location_name, location.id, expected_id)
                )
                continue

            resolved[short_form] = location

        if errors:
            raise CommandError(
                "Location check failed, nothing was written:\n  " + "\n  ".join(errors)
            )
        return resolved

    def _build_plan(self, locations):
        """Pair every sheet row with its employee and target location."""
        seen = set()
        duplicates = []
        missing = []
        unmapped = []
        plan = []

        for raw_id, name, site in ROWS:
            employee_id = EMPLOYEE_ID_PREFIX + raw_id

            if employee_id in seen:
                duplicates.append(employee_id)
                continue
            seen.add(employee_id)

            if site not in locations:
                unmapped.append((employee_id, name, site))
                continue

            employee = EmployeeBasicInformation.objects.filter(pk=employee_id).first()
            if employee is None:
                missing.append((employee_id, name, site))
                continue

            new_location = locations[site]
            plan.append({
                'pk': employee_id,
                'sheet_name': name,
                'site': site,
                'old_location_id': employee.employee_salary_location_id,
                'old_location_name': (
                    employee.employee_salary_location.name
                    if employee.employee_salary_location else ''
                ),
                'new_location': new_location,
                'changes': employee.employee_salary_location_id != new_location.id,
            })

        problems = []
        if duplicates:
            problems.append("duplicate employee ids in the sheet: %s" % ", ".join(duplicates))
        if missing:
            problems.append(
                "employee ids not found in the database: %s"
                % ", ".join("%s (%s)" % (pk, nm) for pk, nm, _ in missing)
            )
        if problems:
            raise CommandError(
                "Pre-flight check failed, nothing was written:\n  " + "\n  ".join(problems)
            )

        return plan, unmapped

    def _report(self, plan, unmapped):
        changed = [item for item in plan if item['changes']]

        self.stdout.write("Rows in sheet with an employee id: %d" % len(ROWS))
        self.stdout.write("Matched employees:                 %d" % len(plan))
        self.stdout.write("Already correct:                   %d" % (len(plan) - len(changed)))
        self.stdout.write("To be updated:                     %d" % len(changed))
        self.stdout.write("Skipped (no site in the sheet):    %d" % len(unmapped))

        if unmapped:
            self.stdout.write("\nSkipped rows:")
            for employee_id, name, site in unmapped:
                self.stdout.write("  %s  %-35s site=%r" % (employee_id, name, site))

        if changed:
            self.stdout.write("\nChanges:")
            for item in sorted(changed, key=lambda i: i['pk']):
                self.stdout.write("  %s  %-35s %s -> %s" % (
                    item['pk'],
                    item['sheet_name'][:35],
                    item['old_location_name'] or 'NULL',
                    item['new_location'].name,
                ))

    def _write_backup(self, plan, backup_dir):
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
        path = os.path.join(backup_dir, 'salary_location_backup-%s.csv' % stamp)

        with open(path, 'w', newline='') as handle:
            writer = csv.writer(handle)
            writer.writerow([
                'employee_id', 'sheet_name', 'old_location_id', 'old_location_name',
                'new_location_id', 'new_location_name', 'changed',
            ])
            for item in plan:
                writer.writerow([
                    item['pk'],
                    item['sheet_name'],
                    item['old_location_id'] if item['old_location_id'] is not None else '',
                    item['old_location_name'],
                    item['new_location'].id,
                    item['new_location'].name,
                    'yes' if item['changes'] else 'no',
                ])
        return path

    def _verify(self, plan):
        """Re-read every touched row inside the transaction before committing."""
        expected = {item['pk']: item['new_location'].id for item in plan}
        actual = dict(
            EmployeeBasicInformation.objects.filter(pk__in=expected).values_list(
                'pk', 'employee_salary_location_id'
            )
        )

        wrong = [pk for pk, location_id in expected.items() if actual.get(pk) != location_id]
        if wrong:
            raise CommandError(
                "Verification failed for %d employees (%s) - rolling back."
                % (len(wrong), ", ".join(wrong[:10]))
            )
