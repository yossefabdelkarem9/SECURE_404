void addpage(){
file *fptr = fopen(dbname , "ab");
char page[pagesize] = {0};
fwrite(page , sizeof(page) , 1 , fptr);
fclose(fptr);


}



void storepage(int pagenumber , char *inputpage){

file *fptr = fopen(dbname , "r+b");
fseek(fptr , pagesize * pagenumber , seek_set);
fwrite(inputpage , pagesize , 1 ,fptr)
fclose(fptr)


}