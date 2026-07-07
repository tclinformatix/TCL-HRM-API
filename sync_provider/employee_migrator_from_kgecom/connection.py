import sys,os
import pymysql, psycopg2,pyodbc
from dotenv import load_dotenv

load_dotenv()

class MSSM:

    def get_old_db_connection(self):
        """Connect to old SQL Server database"""
        server = os.environ.get('old_database_server')
        database = os.environ.get('old_database_name')
        conn_str = (
            "Driver={ODBC Driver 17 for SQL Server};"
            f"Server={server};"
            f"Database={database};"
            "Trusted_Connection=Yes;"
        )
        return pyodbc.connect(conn_str)