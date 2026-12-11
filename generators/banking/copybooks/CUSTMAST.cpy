      * Header record (padded to the data record length). EXTRACT-TYPE: F full snapshot, D delta.
       01  CUSTMAST-HEADER.
           05  REC-TYPE               PIC X(1).           *> pos 1-1
           05  FILE-ID                PIC X(8).           *> pos 2-9
           05  BUSINESS-DATE          PIC 9(8).           *> pos 10-17
           05  EXTRACT-TYPE           PIC X(1).           *> pos 18-18
           05  CREATED-TS             PIC 9(14).          *> pos 19-32

      * Moustache Bank core banking extract - generated from generators/banking/fixed_width.py.
      * ASCII, one record per line, every line 227 characters. Record types: H header, D data, T trailer.
      * ACTION-CODE: A added, C changed, D closed (full snapshots contain only A).
      * BIRTH-DATE YYYYMMDD, 00000000 = unknown (businesses).
       01  CUSTMAST-DATA.
           05  REC-TYPE               PIC X(1).           *> pos 1-1
           05  ACTION-CODE            PIC X(1).           *> pos 2-2
           05  CUST-ID                PIC X(10).          *> pos 3-12
           05  CUST-TYPE              PIC X(1).           *> pos 13-13
           05  LAST-NAME              PIC X(30).          *> pos 14-43
           05  FIRST-NAME             PIC X(20).          *> pos 44-63
           05  COMPANY-NAME           PIC X(40).          *> pos 64-103
           05  BIRTH-DATE             PIC 9(8).           *> pos 104-111
           05  TAX-ID-MASKED          PIC X(11).          *> pos 112-122
           05  CITY                   PIC X(25).          *> pos 123-147
           05  STATE                  PIC X(2).           *> pos 148-149
           05  ZIP                    PIC X(5).           *> pos 150-154
           05  PHONE                  PIC X(10).          *> pos 155-164
           05  EMAIL                  PIC X(50).          *> pos 165-214
           05  CUSTOMER-SINCE         PIC 9(8).           *> pos 215-222
           05  BRANCH                 PIC X(4).           *> pos 223-226
           05  STATUS                 PIC X(1).           *> pos 227-227

      * Trailer record: number of D records.
       01  CUSTMAST-TRAILER.
           05  REC-TYPE               PIC X(1).           *> pos 1-1
           05  RECORD-COUNT           PIC 9(9).           *> pos 2-10
